from typing import Final

import anyio
from fastapi import HTTPException
from sqlalchemy import select

from harbor import approval
from harbor.database import now
from harbor.dataset_records import IngestionSession, record_ingestion_event
from harbor.store import locked_workspace_row, workspace_from_row, write_workspace_row
from harbor.summary_contracts import SUMMARY_ENGINE_VERSION
from harbor.summary_engine import calculate_summary
from harbor.summary_rows import SummaryRunRow
from harbor.summary_run_contracts import SummaryDecision, SummaryRun, canonical_sha256
from harbor.summary_snapshot import resolve_summary_input
from harbor.summary_store import get_version, run_contract
from harbor.summary_visibility import run_visible

BINDING_FIELDS: Final = frozenset(
    {
        "definition_version",
        "input_revision_id",
        "expected_version",
        "definition_sha256",
        "engine_version",
        "manifest_sha256",
        "source_lineage_sha256",
        "result_sha256",
        "lineage_sha256",
    }
)
CONTENT_FIELDS: Final = BINDING_FIELDS | {
    "input_manifest",
    "source_rows",
    "result",
    "dataset_id",
    "input_quality_report",
    "input_acknowledged_warning_ids",
}


def publication_sha256(value: SummaryRun) -> str:
    return canonical_sha256(
        value.model_dump(mode="json", include=set(CONTENT_FIELDS) - {"expected_version"})
    )


async def calculate_run(scope: IngestionSession, value: SummaryRun) -> SummaryRun:
    definition = await get_version(scope, value.summary_id, value.definition_version)
    if (
        canonical_sha256(definition.model_dump(mode="json")) != value.definition_sha256
        or definition.dataset_id != value.dataset_id
        or definition.engine_version != value.engine_version
        or value.engine_version != SUMMARY_ENGINE_VERSION
    ):
        raise HTTPException(409, "Summary definition or engine changed; create a new preview")
    source = await resolve_summary_input(scope, value.dataset_id, value.input_revision_id)
    result = await anyio.to_thread.run_sync(
        calculate_summary, definition, source.records, source.properties
    )
    return value.model_copy(
        update={
            "status": "ready",
            "input_manifest": source.manifest,
            "input_quality_report": source.revision.quality_report,
            "input_acknowledged_warning_ids": tuple(source.revision.acknowledged_warning_ids),
            "manifest_sha256": canonical_sha256(source.manifest.model_dump(mode="json")),
            "source_rows": tuple(source.lineage),
            "source_lineage_sha256": canonical_sha256(
                [item.model_dump(mode="json") for item in source.lineage]
            ),
            "result": result,
            "result_sha256": result.result_sha256,
            "lineage_sha256": result.lineage_sha256,
            "errors": (),
        }
    )


async def decide_run(
    scope: IngestionSession, row: SummaryRunRow, request: SummaryDecision, *, approve: bool
) -> SummaryRun:
    member = approval.require_proposer(scope.user)
    value = await run_contract(scope, row)
    item = approval.creator_item("summary_run", value.id, value.created_by)
    await approval.require_capable(scope.session, member, item, shown=True)
    await approval.require_approver(
        scope.session, member, item, reads_all=await run_visible(scope, value)
    )
    if request.model_dump(include=set(BINDING_FIELDS)) != value.model_dump(
        include=set(BINDING_FIELDS)
    ):
        raise HTTPException(
            409, "Review must bind to the exact definition, input, result and lineage"
        )
    decision_sha = canonical_sha256(
        {"approve": approve, "request": request.model_dump(mode="json")}
    )
    prior_decision = await scope.session.scalar(
        select(SummaryRunRow).where(
            SummaryRunRow.decision_request_id == str(request.request_id),
        )
    )
    if prior_decision:
        if (
            prior_decision.id != row.id
            or value.decision_sha256 != decision_sha
            or value.reviewed_by != scope.user.id
        ):
            raise HTTPException(409, "Decision request ID already used for another review")
        return value
    if value.status != "ready" and (approve or value.status != "blocked"):
        raise HTTPException(
            409, "Only ready previews can publish; ready or blocked can be rejected"
        )
    publication_id, applied_version = None, None
    if approve:
        computed = await calculate_run(scope, value)
        if computed.model_dump(include=set(CONTENT_FIELDS)) != value.model_dump(
            include=set(CONTENT_FIELDS)
        ):
            raise HTTPException(409, "Summary preview integrity mismatch; create a new preview")
        publication_sha = publication_sha256(value)
        prior = await scope.session.scalar(
            select(SummaryRunRow).where(
                SummaryRunRow.publication_sha256 == publication_sha,
            )
        )
        if prior:
            published = SummaryRun.model_validate_json(prior.payload_json)
            publication_id, applied_version = published.publication_id, published.applied_version
        else:
            if scope.workspace.meta.version != value.expected_version:
                raise HTTPException(
                    409, "Preview is stale; create a preview against the current workspace"
                )
            workspace_row = await locked_workspace_row(scope.session)
            aggregate = workspace_from_row(workspace_row)
            applied_version = aggregate.meta.version + 1
            write_workspace_row(
                workspace_row,
                aggregate.model_copy(
                    update={"meta": aggregate.meta.model_copy(update={"version": applied_version})}
                ),
            )
            publication_id = value.id
            row.publication_sha256 = publication_sha
    result = value.model_copy(
        update={
            "status": "published" if approve else "rejected",
            "reviewed_by": scope.user.id,
            "reviewed_at": now().isoformat(),
            "decision_request_id": request.request_id,
            "decision_sha256": decision_sha,
            "publication_id": publication_id,
            "applied_version": applied_version,
        }
    )
    row.decision_request_id = str(request.request_id)
    row.payload_json = result.model_dump_json()
    operation = "summary.rejected"
    if approve:
        operation = (
            "summary.published" if publication_id == value.id else "summary.publication.reused"
        )
    await record_ingestion_event(scope, operation, value.id)
    return result
