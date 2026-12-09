from collections.abc import AsyncIterator
from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import entities, object_sets, source_policy
from harbor.auth import Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.entity_contracts import (
    NO_NUL,
    DashboardKpis,
    EntityPage,
    EntityQuery,
    EntitySearch,
)

QUERY_TIMEOUT: Final = "Query took too long; narrow the search"


def create_entity_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.post("/entities/query")
    async def query(
        request: EntityQuery,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> EntityPage:
        timeout = f"SET LOCAL statement_timeout = '{object_sets.STATEMENT_TIMEOUT}'"
        await session.execute(text(timeout))
        try:
            visibility = await source_policy.visibility_for(session, user)
            return await entities.query_entities(session, visibility, request)
        except (entities.UnknownEntityType, entities.UnsortableColumn) as error:
            raise HTTPException(422, str(error)) from None
        except DBAPIError as error:
            if str(getattr(error.orig, "sqlstate", "")) == "57014":
                raise HTTPException(503, QUERY_TIMEOUT) from None
            raise

    @router.get("/entities/search")
    async def search(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
        q: Annotated[str, Query(max_length=200, pattern=NO_NUL)] = "",
    ) -> EntitySearch:
        visibility = await source_policy.visibility_for(session, user)
        return await entities.search_entities(session, visibility, q)

    @router.get("/dashboard/kpis")
    async def kpis(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> DashboardKpis:
        visibility = await source_policy.visibility_for(session, user)
        return await entities.dashboard_kpis(session, visibility, user)

    return router
