from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from harbor import approval
from harbor.api_contracts import ApprovalEligibility
from harbor.database import JobRow
from harbor.dataset_contracts import DatasetRevision, PreviewRequest, RevisionDecision
from harbor.dataset_records import (
    IngestionSession,
    get_dataset,
    get_revision,
    record_ingestion_event,
    revision_contract,
)
from harbor.dataset_review import decide_revision, queue_preview
from harbor.dataset_routes import ScopeProvider
from harbor.dataset_rows import DatasetRevisionRow
from harbor.source_datasets import readable_revision, require_revision, require_upload


def revision_router(provider: ScopeProvider) -> APIRouter:
    router = APIRouter()

    @router.post("/{dataset_id}/previews", status_code=202)
    async def preview(
        dataset_id: str,
        payload: PreviewRequest,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> DatasetRevision:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        await require_upload(scope, dataset, payload.upload_id)
        return await require_revision(scope, await queue_preview(scope, dataset, payload))

    @router.get("/{dataset_id}/revisions")
    async def revisions(
        dataset_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> list[DatasetRevision]:
        dataset = await get_dataset(scope.session, dataset_id)
        values: list[DatasetRevision] = []
        for row in await scope.session.scalars(
            select(DatasetRevisionRow)
            .where(DatasetRevisionRow.dataset_id == dataset.id)
            .order_by(DatasetRevisionRow.number.desc())
        ):
            readable = await readable_revision(scope, await revision_contract(scope.session, row))
            if readable is not None:
                values.append(readable)
        return values

    @router.get("/{dataset_id}/revisions/{revision_id}")
    async def detail(
        dataset_id: str, revision_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> DatasetRevision:
        dataset = await get_dataset(scope.session, dataset_id)
        row = await get_revision(scope.session, dataset, revision_id)
        return await require_revision(scope, await revision_contract(scope.session, row))

    @router.get("/{dataset_id}/revisions/{revision_id}/approval")
    async def revision_approval(
        dataset_id: str, revision_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> ApprovalEligibility:
        member = approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        row = await get_revision(scope.session, dataset, revision_id)
        stored = await revision_contract(scope.session, row)
        value = await require_revision(scope, stored)
        item = approval.creator_item("dataset_revision", stored.id, stored.created_by)
        whole = scope.visibility.readable is None or value == stored
        status = await approval.approver_status(scope.session, member, item, reads_all=whole)
        return ApprovalEligibility(can_approve=status.can_approve, reason=status.reason)

    @router.post("/{dataset_id}/revisions/{revision_id}/cancel")
    async def cancel(
        dataset_id: str, revision_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> DatasetRevision:
        member = approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        row = await get_revision(scope.session, dataset, revision_id)
        stored = await revision_contract(scope.session, row)
        value = await require_revision(scope, stored)
        if value.created_by != member.id:
            item = approval.creator_item("dataset_revision", stored.id, stored.created_by)
            whole = scope.visibility.readable is None or value == stored
            status = await approval.approver_status(scope.session, member, item, reads_all=whole)
            if not status.can_approve:
                raise HTTPException(403, "Cancel your own preview or ask an approver")
        job = await scope.session.get(JobRow, value.job_id, with_for_update=True)
        if job and job.status in {"queued", "running"}:
            job.status = "cancelled"
            await record_ingestion_event(scope, "dataset.preview.cancelled", value.id)
        return await require_revision(scope, await revision_contract(scope.session, row))

    @router.post("/{dataset_id}/revisions/{revision_id}/approve")
    async def approve(
        dataset_id: str,
        revision_id: str,
        payload: RevisionDecision,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> DatasetRevision:
        dataset = await get_dataset(scope.session, dataset_id)
        row = await get_revision(scope.session, dataset, revision_id)
        await require_revision(scope, await revision_contract(scope.session, row))
        return await require_revision(
            scope, await decide_revision(scope, row, payload, approve=True)
        )

    @router.post("/{dataset_id}/revisions/{revision_id}/reject")
    async def reject(
        dataset_id: str,
        revision_id: str,
        payload: RevisionDecision,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> DatasetRevision:
        dataset = await get_dataset(scope.session, dataset_id)
        row = await get_revision(scope.session, dataset, revision_id)
        await require_revision(scope, await revision_contract(scope.session, row))
        return await require_revision(
            scope, await decide_revision(scope, row, payload, approve=False)
        )

    return router
