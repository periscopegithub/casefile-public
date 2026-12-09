from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy import select

from harbor import approval
from harbor.api_contracts import ApprovalEligibility
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.dataset_records import IngestionSession, record_ingestion_event
from harbor.dataset_routes import ingestion_scope
from harbor.org_rules import HIGHER_TEAM_ONLY
from harbor.summary_contracts import CreateSummary, SaveSummaryVersion, Summary, SummaryVersion
from harbor.summary_review import decide_run
from harbor.summary_rows import SummaryRow
from harbor.summary_run_contracts import PreviewSummary, SummaryDecision, SummaryRun
from harbor.summary_snapshot_contracts import SummarySourceRow
from harbor.summary_store import (
    create_summary,
    get_run,
    get_summary,
    get_version,
    queue_run,
    run_contract,
    runs,
    save_version,
    versions,
)
from harbor.summary_visibility import run_visible


def create_summary_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/summaries")
    provider = ingestion_scope(database, settings)

    @router.get("")
    async def catalog(scope: Annotated[IngestionSession, Depends(provider)]) -> list[Summary]:
        values = [
            Summary.model_validate_json(row.payload_json)
            for row in await scope.session.scalars(select(SummaryRow).order_by(SummaryRow.id))
        ]
        return values

    @router.post("", status_code=201)
    async def create(
        payload: CreateSummary, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> Summary:
        approval.require_proposer(scope.user)
        return await create_summary(scope, payload)

    @router.get("/{summary_id}")
    async def inspect(
        summary_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> Summary:
        return await get_summary(scope, summary_id)

    @router.get("/{summary_id}/versions")
    async def list_versions(
        summary_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> list[SummaryVersion]:
        return await versions(scope, summary_id)

    @router.get("/{summary_id}/versions/{version}")
    async def inspect_version(
        summary_id: str,
        version: Annotated[int, Path(ge=1)],
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> SummaryVersion:
        return await get_version(scope, summary_id, version)

    @router.post("/{summary_id}/versions", status_code=201)
    async def create_version(
        summary_id: str,
        payload: SaveSummaryVersion,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> SummaryVersion:
        approval.require_proposer(scope.user)
        return await save_version(scope, summary_id, payload)

    @router.post("/{summary_id}/runs", status_code=202)
    async def preview(
        summary_id: str,
        payload: PreviewSummary,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> SummaryRun:
        approval.require_proposer(scope.user)
        return await queue_run(scope, summary_id, payload)

    @router.get("/{summary_id}/runs")
    async def list_runs(
        summary_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> list[SummaryRun]:
        await get_summary(scope, summary_id)
        return await runs(scope, summary_id)

    @router.get("/{summary_id}/runs/{run_id}")
    async def inspect_run(
        summary_id: str, run_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> SummaryRun:
        return await run_contract(scope, await get_run(scope, summary_id, run_id))

    @router.get("/{summary_id}/runs/{run_id}/approval")
    async def run_approval(
        summary_id: str, run_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> ApprovalEligibility:
        member = approval.require_proposer(scope.user)
        value = await run_contract(scope, await get_run(scope, summary_id, run_id))
        item = approval.creator_item("summary_run", value.id, value.created_by)
        if not approval.capable(member):
            decision = await approval.org_decision(scope.session, member, item)
            return ApprovalEligibility(
                can_approve=False, reason=decision.reason or HIGHER_TEAM_ONLY
            )
        status = await approval.approver_status(
            scope.session, member, item, reads_all=await run_visible(scope, value)
        )
        return ApprovalEligibility(can_approve=status.can_approve, reason=status.reason)

    @router.post("/{summary_id}/runs/{run_id}/cancel")
    async def cancel(
        summary_id: str, run_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> SummaryRun:
        member = approval.require_proposer(scope.user)
        row = await get_run(scope, summary_id, run_id)
        value = await run_contract(scope, row)
        if value.created_by != member.id:
            item = approval.creator_item("summary_run", value.id, value.created_by)
            status = await approval.approver_status(
                scope.session, member, item, reads_all=await run_visible(scope, value)
            )
            if not status.can_approve:
                raise HTTPException(403, "Cancel your own preview or ask an approver")
        job = await scope.session.get(JobRow, value.job_id, with_for_update=True)
        if job and job.status in {"queued", "running"}:
            job.status = "cancelled"
            row.payload_json = value.model_copy(update={"status": "cancelled"}).model_dump_json()
            await record_ingestion_event(scope, "summary.preview.cancelled", value.id)
        return await run_contract(scope, row)

    @router.post("/{summary_id}/runs/{run_id}/approve")
    async def approve(
        summary_id: str,
        run_id: str,
        payload: SummaryDecision,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> SummaryRun:
        return await decide_run(
            scope, await get_run(scope, summary_id, run_id), payload, approve=True
        )

    @router.post("/{summary_id}/runs/{run_id}/reject")
    async def reject(
        summary_id: str,
        run_id: str,
        payload: SummaryDecision,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> SummaryRun:
        return await decide_run(
            scope, await get_run(scope, summary_id, run_id), payload, approve=False
        )

    @router.get("/{summary_id}/runs/{run_id}/groups/{group_index}/contributions")
    async def contributions(
        summary_id: str,
        run_id: str,
        group_index: Annotated[int, Path(ge=0)],
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> list[SummarySourceRow]:
        value = await inspect_run(summary_id, run_id, scope)
        if value.result is None or group_index >= len(value.result.groups):
            raise HTTPException(404, "Summary group not found")
        ids = set(value.result.groups[group_index].source_ids)
        return [row for row in value.source_rows if row.source_id in ids]

    return router
