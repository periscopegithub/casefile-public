from collections.abc import AsyncIterator
from hashlib import sha256
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval, ontograph_seed_load, org_store, source_policy
from harbor.api_contracts import ApprovalEligibility
from harbor.auth import Identity, Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database, EvidenceRow
from harbor.evidence_files import write_payload
from harbor.import_actions import ImportReview, approve_import, rollback_import
from harbor.import_contracts import ImportBatch, ImportDecision, ImportState
from harbor.import_preview import stage_import
from harbor.import_rows import ImportBatchRow
from harbor.ontograph_seed_source import bundled_snapshot
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.org_rules import HIGHER_TEAM_ONLY, TEAM_CANNOT_APPROVE
from harbor.source_datasets import import_visible
from harbor.store import graph_is_empty, load_workspace


async def reads_nothing(session: AsyncSession, visibility: source_policy.Visibility) -> bool:
    for model, scoped in (
        (ObjectRow, visibility.objects),
        (LinkRow, visibility.links),
        (EvidenceRow, visibility.evidence),
    ):
        if await session.scalar(scoped(select(model.id), model).limit(1)) is not None:
            return False
    return True


def create_import_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/imports")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    async def batch_row(
        batch_id: str, session: AsyncSession, user: Identity
    ) -> tuple[ImportBatchRow, Member]:
        row = await session.get(ImportBatchRow, batch_id, with_for_update=True)
        await org_store.share_lock(session)
        member = await require_member(session, user, lock=True)
        visibility = await source_policy.visibility_for(session, member)
        if row is None or not await import_visible(session, visibility, row):
            raise HTTPException(404, "Import batch not found")
        return row, member

    async def decided(
        batch_id: str, session: AsyncSession, user: Member
    ) -> tuple[ImportBatchRow, Member]:
        await approval.require_capable(session, user, None, shown=False)
        await load_workspace(session, locked=True)
        row, member = await batch_row(batch_id, session, user)
        batch = ImportBatch.model_validate_json(row.payload_json)
        await approval.require_approver(
            session,
            member,
            approval.creator_item("import_batch", batch.id, batch.created_by),
            reads_all=True,
        )
        return row, member

    @router.get("")
    async def batches(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[ImportBatch]:
        visibility = await source_policy.visibility_for(session, user)
        return sorted(
            [
                ImportBatch.model_validate_json(r.payload_json)
                for r in await session.scalars(select(ImportBatchRow))
                if await import_visible(session, visibility, r)
            ],
            key=lambda b: b.created_at,
            reverse=True,
        )

    @router.get("/state")
    async def state(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ImportState:
        capable = approval.capable(user)
        if capable:
            empty = await graph_is_empty(session)
        else:
            empty = await reads_nothing(session, await source_policy.visibility_for(session, user))
        return ImportState(
            graph_empty=empty,
            can_preview=capable,
            reason=None if capable else TEAM_CANNOT_APPROVE,
        )

    @router.get("/{batch_id}/approval")
    async def batch_approval(
        batch_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ApprovalEligibility:
        row = await session.get(ImportBatchRow, batch_id)
        visibility = await source_policy.visibility_for(session, user)
        if row is None or not await import_visible(session, visibility, row):
            raise HTTPException(404, "Import batch not found")
        if not approval.capable(user):
            return ApprovalEligibility(can_approve=False, reason=HIGHER_TEAM_ONLY)
        batch = ImportBatch.model_validate_json(row.payload_json)
        status = await approval.approver_status(
            session,
            user,
            approval.creator_item("import_batch", batch.id, batch.created_by),
            reads_all=True,
        )
        return ApprovalEligibility(can_approve=status.can_approve, reason=status.reason)

    @router.post("/preview")
    async def preview(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ImportBatch:
        if not approval.capable(user):
            raise HTTPException(403, TEAM_CANNOT_APPROVE)
        workspace = await load_workspace(session, locked=True)
        if not await graph_is_empty(session):
            raise HTTPException(409, "Import needs an empty graph")
        try:
            await ontograph_seed_load.register_sources(session, user.id)
        except org_store.OrgError as error:
            raise HTTPException(error.status, error.detail) from None
        source = bundled_snapshot()
        write_payload(settings.data_dir, source.raw_sql.encode())
        return await stage_import(session, workspace, source, user.id)

    @router.post("/{batch_id}/approve")
    async def approve(
        batch_id: str,
        decision: ImportDecision,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ImportBatch:
        row, member = await decided(batch_id, session, user)
        return await approve_import(session, row, ImportReview(member.id, decision, settings))

    @router.post("/{batch_id}/rollback")
    async def rollback(
        batch_id: str,
        decision: ImportDecision,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ImportBatch:
        row, member = await decided(batch_id, session, user)
        return await rollback_import(session, row, ImportReview(member.id, decision, settings))

    @router.get("/{batch_id}/source")
    async def source(
        batch_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Response:
        row, _ = await batch_row(batch_id, session, user)
        payload = (settings.data_dir / "evidence" / row.source_sha256).read_bytes()
        if sha256(payload).hexdigest() != row.source_sha256:
            raise HTTPException(409, "Staged source checksum mismatch")
        return Response(
            payload,
            media_type="text/plain",
            headers={"Content-Disposition": 'attachment; filename="ontograph-seed-source.sql"'},
        )

    @router.get("/{batch_id}/canonical")
    async def canonical(
        batch_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Response:
        row, _ = await batch_row(batch_id, session, user)
        return Response(
            row.source_json,
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="ontograph-seed-canonical.json"'},
        )

    return router
