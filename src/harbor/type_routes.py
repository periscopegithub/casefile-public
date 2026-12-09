from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval, source_policy, type_store
from harbor.auth import Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.requests import TypeChangeRequest
from harbor.store import load_workspace
from harbor.type_contracts import Definition, TypeRegistry
from harbor.type_preview import TypePreview, preview
from harbor.type_proposals import prepare_type_change
from harbor.type_store import KINDS


def create_type_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/types")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.get("")
    async def registry(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> TypeRegistry:
        return await type_store.load_registry(session)

    @router.get("/{type_kind}/{type_id}/versions")
    async def versions(
        type_kind: str,
        type_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[Definition]:
        if type_kind not in KINDS:
            raise HTTPException(404, "Type not found")
        found = await type_store.versions(session, type_kind, type_id)
        if not found:
            raise HTTPException(404, "Type not found")
        return found

    @router.post("/preview")
    async def impact(
        payload: TypeChangeRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> TypePreview:
        approval.require_proposer(user)
        change = await prepare_type_change(session, payload)
        workspace = await load_workspace(session, ontology=False)
        visibility = await source_policy.visibility_for(session, user)
        return await preview(session, workspace, change, visibility, user.id)

    return router
