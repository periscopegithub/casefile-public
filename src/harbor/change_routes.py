import asyncio
import json
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.auth import Identity, Member, identify, require_member
from harbor.change_contracts import FeedHistoryPage, FeedPage
from harbor.change_hub import ChangeHub
from harbor.change_reader import (
    BadCursor,
    FeedRestarted,
    load_head,
    read_after,
    read_before,
    refuse,
)
from harbor.config import Settings
from harbor.database import Database

LIFETIME = 90.0
HEARTBEAT = 15.0


def create_change_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/changes")
    hub = ChangeHub(database)

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.get("")
    async def changes(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
        after: Annotated[str | None, Query(max_length=60)] = None,
        before: Annotated[str | None, Query(max_length=60)] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> FeedPage | FeedHistoryPage:
        if after is not None and before is not None:
            raise HTTPException(422, "Use either after or before")
        try:
            if before is not None:
                return await read_before(session, user, before, limit)
            return await read_after(session, user, after, limit)
        except (BadCursor, FeedRestarted) as exc:
            raise refuse(exc) from exc

    @router.get("/stream")
    async def stream(
        user: Annotated[Member, Depends(identity)],
        after: Annotated[str, Query(max_length=60)],
        max_seconds: Annotated[float, Query(gt=0, le=LIFETIME)] = LIFETIME,
        max_events: Annotated[int | None, Query(ge=1, le=1000)] = None,
    ) -> StreamingResponse:
        async with database.sessions.begin() as session:
            try:
                (await load_head(session)).position(after)
            except (BadCursor, FeedRestarted) as exc:
                raise refuse(exc) from exc
        hub.check(user.id)
        return StreamingResponse(
            events(user, after, max_seconds, max_events),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    async def events(
        user: Identity, cursor: str, max_seconds: float, max_events: int | None
    ) -> AsyncIterator[str]:
        # Output timing must not depend on hidden changes: heartbeats keep a fixed schedule, and a
        # wake-up only writes when it has visible entries. Cursor-only moves wait for a heartbeat.
        loop = asyncio.get_running_loop()
        started = loop.time()
        beat = started + HEARTBEAT
        sent = 0
        hub.open(user.id)
        seen = hub.version()
        try:
            yield ": connected\n\n"
            while True:
                now = loop.time()
                if now >= started + max_seconds:
                    yield "event: reconnect\ndata: {}\n\n"
                    return
                woken = await hub.wait(seen, min(beat, started + max_seconds) - now)
                ticked = loop.time() >= beat
                if not woken and not ticked:
                    continue
                seen = hub.version()
                try:
                    async with database.sessions.begin() as session:
                        page = await read_after(session, user, cursor, 100)
                except FeedRestarted:
                    yield "event: restarted\ndata: {}\n\n"
                    return
                except HTTPException:
                    yield "event: closed\ndata: {}\n\n"
                    return
                for entry in page.entries:
                    yield f"event: change\ndata: {entry.model_dump_json()}\n\n"
                    sent += 1
                if page.entries or ticked:
                    cursor = page.cursor
                    yield f"event: cursor\ndata: {json.dumps({'cursor': cursor})}\n\n"
                if max_events is not None and sent >= max_events:
                    return
                if ticked:
                    beat += HEARTBEAT
                    yield ": heartbeat\n\n"
        finally:
            hub.close(user.id)

    return router
