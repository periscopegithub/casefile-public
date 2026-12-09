"""Source documents: the readable evidence list and one document (Task 18, D-18, D-19)."""

from collections.abc import AsyncIterator
from typing import Annotated, Final

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import source_policy
from harbor.auth import Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database, EvidenceRow
from harbor.entity_contracts import NO_NUL
from harbor.entity_detail_contracts import SourceDocument, SourceItem, SourcePage
from harbor.retrieval import evidence_page
from harbor.schemas import Evidence
from harbor.source_policy import Visibility, project_evidence, source_labels

NOT_FOUND: Final = "Evidence not found"


async def list_sources(
    session: AsyncSession, visibility: Visibility, q: str, page: int, per_page: int
) -> SourcePage:
    items, total = await evidence_page(
        session, q.strip(), visibility.readable, offset=(page - 1) * per_page, limit=per_page
    )
    labels = await source_labels(session, {item.data_source_id for item in items})
    return SourcePage(
        items=[
            SourceItem(
                id=item.id,
                title=item.title,
                kind=item.kind,
                occurred_at=item.occurred_at,
                source_label=labels.get(item.data_source_id, item.data_source_id),
            )
            for item in items
        ],
        total=total,
        page=page,
        per_page=per_page,
    )


async def source_document(
    session: AsyncSession, visibility: Visibility, evidence_id: str
) -> SourceDocument | None:
    if "\x00" in evidence_id:
        return None
    row = await session.scalar(
        visibility.evidence(select(EvidenceRow).where(EvidenceRow.id == evidence_id))
    )
    if row is None:
        return None
    shown = await project_evidence(
        session, visibility, [Evidence.model_validate_json(row.payload_json)]
    )
    if not shown:
        return None
    [item] = shown
    labels = await source_labels(session, {item.data_source_id})
    return SourceDocument(
        id=item.id,
        title=item.title,
        kind=item.kind,
        content=item.content,
        occurred_at=item.occurred_at,
        locator=item.locator,
        version=item.version,
        sha256=item.sha256,
        file_sha256=item.file_sha256,
        entity_ids=item.entity_ids,
        data_source_id=item.data_source_id,
        source_label=labels.get(item.data_source_id, item.data_source_id),
    )


def create_source_document_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/sources")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.get("")
    async def sources(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
        q: Annotated[str, Query(max_length=200, pattern=NO_NUL)] = "",
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
        per_page: Annotated[int, Query(ge=1, le=50)] = 25,
    ) -> SourcePage:
        visibility = await source_policy.visibility_for(session, user)
        return await list_sources(session, visibility, q, page, per_page)

    @router.get("/{evidence_id}")
    async def document(
        evidence_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> SourceDocument:
        visibility = await source_policy.visibility_for(session, user)
        found = await source_document(session, visibility, evidence_id)
        if found is None:
            raise HTTPException(404, NOT_FOUND)
        return found

    return router
