from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import source_policy
from harbor.auth import Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.graph_contracts import (
    AnalysisRequest,
    GraphAnalysis,
    GraphRequest,
    GraphSlice,
    GraphView,
    SaveGraphView,
)
from harbor.graph_queries import graph_analysis, graph_slice, require_nodes
from harbor.graph_views import GraphViewRow, view_contract
from harbor.ontology_rows import ObjectRow
from harbor.source_policy import ALLOW_ALL, Visibility


async def readable_view(
    session: AsyncSession, visibility: Visibility, row: GraphViewRow
) -> GraphView:
    """A saved view without the objects its owner may no longer see."""
    view = view_contract(row)
    if visibility is ALLOW_ALL:
        return view
    named = {node.id for node in view.state.nodes} | set(view.state.hidden_ids)
    visible = set(
        await session.scalars(
            visibility.objects(select(ObjectRow.id).where(ObjectRow.id.in_(named)))
        )
    )
    state = view.state.model_copy(
        update={
            "nodes": [node for node in view.state.nodes if node.id in visible],
            "hidden_ids": [i for i in view.state.hidden_ids if i in visible],
        }
    )
    return view.model_copy(update={"state": state})


def create_graph_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/graph")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.post("")
    async def read_graph(
        query: GraphRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> GraphSlice:
        visibility = await source_policy.visibility_for(session, user)
        return await graph_slice(session, query, visibility)

    @router.post("/analyze")
    async def analyze(
        query: AnalysisRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> GraphAnalysis:
        visibility = await source_policy.visibility_for(session, user)
        return await graph_analysis(session, query, visibility)

    @router.get("/views")
    async def views(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[GraphView]:
        rows = await session.scalars(
            select(GraphViewRow)
            .where(GraphViewRow.user_id == user.id)
            .order_by(GraphViewRow.name, GraphViewRow.id)
            .limit(20)
        )
        visibility = await source_policy.visibility_for(session, user)
        return [await readable_view(session, visibility, row) for row in rows]

    @router.get("/views/{view_id}")
    async def read_view(
        view_id: UUID,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> GraphView:
        row = await session.get(GraphViewRow, (user.id, str(view_id)))
        if row is None:
            raise HTTPException(404, "View not found")
        visibility = await source_policy.visibility_for(session, user)
        return await readable_view(session, visibility, row)

    @router.put("/views/{view_id}")
    async def save_view(
        view_id: UUID,
        candidate: SaveGraphView,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> GraphView:
        visibility = await source_policy.visibility_for(session, user)
        nodes = {node.id for node in candidate.state.nodes}
        await require_nodes(session, nodes, visibility)
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:scope))"),
            {"scope": f"graph-view:{user.id}"},
        )
        row = await session.get(GraphViewRow, (user.id, str(view_id)))
        if row is None:
            if candidate.expected_version != 0:
                raise HTTPException(409, "View no longer exists; save a new view")
            count = await session.scalar(
                select(func.count())
                .select_from(GraphViewRow)
                .where(GraphViewRow.user_id == user.id)
            )
            if (count or 0) >= 20:
                raise HTTPException(409, "Maximum 20 saved views per account")
            row = GraphViewRow(user_id=user.id, id=str(view_id), version=0)
            session.add(row)
        if row.version != candidate.expected_version:
            raise HTTPException(409, "View changed in another session; reload before saving")
        row.name = candidate.name.strip()
        row.version += 1
        row.payload = candidate.state.model_dump(mode="json")
        await session.flush()
        return view_contract(row)

    @router.delete("/views/{view_id}")
    async def delete_view(
        view_id: UUID,
        expected_version: int,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> GraphView:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:scope))"),
            {"scope": f"graph-view:{user.id}"},
        )
        row = await session.get(GraphViewRow, (user.id, str(view_id)))
        if row is None:
            raise HTTPException(404, "View not found")
        if row.version != expected_version:
            raise HTTPException(409, "View changed in another session; reload before deleting")
        visibility = await source_policy.visibility_for(session, user)
        result = await readable_view(session, visibility, row)
        await session.delete(row)
        return result

    return router
