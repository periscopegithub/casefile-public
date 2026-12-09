from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from harbor.database import JobRow, now
from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_records import (
    IngestionSession,
    get_dataset,
    get_revision,
    record_ingestion_event,
)
from harbor.jobs import refuse_active_job
from harbor.source_datasets import readable_revision
from harbor.summary_contracts import CreateSummary, SaveSummaryVersion, Summary, SummaryVersion
from harbor.summary_rows import SummaryRow, SummaryRunRow, SummaryVersionRow
from harbor.summary_run_contracts import PreviewSummary, SummaryRun, canonical_sha256
from harbor.summary_visibility import run_visible


async def runs(scope: IngestionSession, summary_id: str) -> list[SummaryRun]:
    values = [
        await run_contract(scope, row)
        for row in await scope.session.scalars(
            select(SummaryRunRow).where(SummaryRunRow.summary_id == summary_id)
        )
    ]
    return sorted(
        [v for v in values if await run_visible(scope, v)],
        key=lambda value: (value.created_at, value.id),
        reverse=True,
    )


async def run_contract(scope: IngestionSession, row: SummaryRunRow) -> SummaryRun:
    value = SummaryRun.model_validate_json(row.payload_json)
    if (value.id, value.summary_id, str(value.request_id)) != (
        row.id,
        row.summary_id,
        row.request_id,
    ) or value.job_id != row.id:
        raise HTTPException(409, "Summary run scope integrity mismatch")
    if value.status in {"queued", "running"}:
        job = await scope.session.get(JobRow, value.job_id)
        if job is None or job.status == "failed":
            return value.model_copy(
                update={
                    "status": "blocked",
                    "errors": (job.error or "Preview job failed",)
                    if job
                    else ("Preview job is missing",),
                }
            )
        if job.status in {"queued", "running", "cancelled"}:
            return SummaryRun.model_validate({**value.model_dump(), "status": job.status})
    return value


async def get_run(scope: IngestionSession, summary_id: str, run_id: str) -> SummaryRunRow:
    row = await scope.session.get(SummaryRunRow, run_id)
    if row is None or row.summary_id != summary_id:
        raise HTTPException(404, "Summary run not found")
    if not await run_visible(scope, await run_contract(scope, row)):
        raise HTTPException(404, "Summary run not found")
    return row


async def get_summary(scope: IngestionSession, summary_id: str) -> Summary:
    row = await scope.session.get(SummaryRow, summary_id)
    if row is None:
        raise HTTPException(404, "Summary not found")
    return Summary.model_validate_json(row.payload_json)


async def versions(scope: IngestionSession, summary_id: str) -> list[SummaryVersion]:
    await get_summary(scope, summary_id)
    return [
        SummaryVersion.model_validate_json(row.payload_json)
        for row in await scope.session.scalars(
            select(SummaryVersionRow)
            .where(SummaryVersionRow.summary_id == summary_id)
            .order_by(SummaryVersionRow.version.desc())
        )
    ]


async def get_version(scope: IngestionSession, summary_id: str, version: int) -> SummaryVersion:
    row = await scope.session.get(SummaryVersionRow, (summary_id, version))
    if row is None:
        raise HTTPException(404, "Summary definition version not found")
    value = SummaryVersion.model_validate_json(row.payload_json)
    if (value.summary_id, value.version) != (summary_id, version):
        raise HTTPException(409, "Summary definition scope integrity mismatch")
    return value


async def create_summary(scope: IngestionSession, request: CreateSummary) -> Summary:
    prior = await scope.session.scalar(
        select(SummaryRow).where(SummaryRow.request_id == str(request.request_id))
    )
    if prior:
        value = Summary.model_validate_json(prior.payload_json)
        if value.name != request.name or value.created_by != scope.user.id:
            raise HTTPException(409, "Request ID already used for another summary")
        return value
    value = Summary(
        **request.model_dump(),
        id=str(uuid4()),
        created_by=scope.user.id,
        created_at=now().isoformat(),
    )
    scope.session.add(
        SummaryRow(
            id=value.id,
            request_id=str(value.request_id),
            payload_json=value.model_dump_json(),
        )
    )
    await record_ingestion_event(scope, "summary.created", value.id)
    return value


async def save_version(
    scope: IngestionSession, summary_id: str, request: SaveSummaryVersion
) -> SummaryVersion:
    existing = await versions(scope, summary_id)
    prior = await scope.session.scalar(
        select(SummaryVersionRow).where(SummaryVersionRow.request_id == str(request.request_id))
    )
    if prior:
        value = SummaryVersion.model_validate_json(prior.payload_json)
        original = SaveSummaryVersion.model_validate(
            value.model_dump(include=set(SaveSummaryVersion.model_fields))
        )
        if (
            original != request
            or value.summary_id != summary_id
            or value.created_by != scope.user.id
        ):
            raise HTTPException(409, "Request ID already used for another definition")
        return value
    dataset = await get_dataset(scope.session, request.dataset_id)
    if dataset.kind != "object":
        raise HTTPException(422, "Summaries require an object dataset")
    value = SummaryVersion(
        **request.model_dump(),
        summary_id=summary_id,
        version=max((v.version for v in existing), default=0) + 1,
        created_by=scope.user.id,
        created_at=now().isoformat(),
    )
    scope.session.add(
        SummaryVersionRow(
            summary_id=summary_id,
            version=value.version,
            request_id=str(request.request_id),
            payload_json=value.model_dump_json(),
        )
    )
    await record_ingestion_event(scope, "summary.version.saved", f"{summary_id}:{value.version}")
    return value


async def queue_run(
    scope: IngestionSession, summary_id: str, request: PreviewSummary
) -> SummaryRun:
    prior = await scope.session.scalar(
        select(SummaryRunRow).where(SummaryRunRow.request_id == str(request.request_id))
    )
    if prior:
        value = await run_contract(scope, prior)
        original = PreviewSummary.model_validate(
            value.model_dump(include=set(PreviewSummary.model_fields))
        )
        if (
            original != request
            or value.summary_id != summary_id
            or value.created_by != scope.user.id
        ):
            raise HTTPException(409, "Request ID already used for another summary preview")
        return value
    definition = await get_version(scope, summary_id, request.definition_version)
    dataset = await get_dataset(scope.session, definition.dataset_id)
    row = await get_revision(scope.session, dataset, request.input_revision_id)
    revision = DatasetRevision.model_validate_json(row.payload_json)
    if await readable_revision(scope, revision) is None:
        raise HTTPException(404, "Revision not found")
    if revision.status != "approved":
        raise HTTPException(409, "Summary inputs require an approved dataset revision")
    if request.expected_version != scope.workspace.meta.version:
        raise HTTPException(409, "Workspace version changed; reload before preview")
    await refuse_active_job(scope.session, "summary_preview", summary_id)
    run_id = str(uuid4())
    value = SummaryRun(
        **request.model_dump(),
        id=run_id,
        job_id=run_id,
        summary_id=summary_id,
        dataset_id=dataset.id,
        status="queued",
        definition_sha256=canonical_sha256(definition.model_dump(mode="json")),
        engine_version=definition.engine_version,
        created_by=scope.user.id,
        created_at=now().isoformat(),
    )
    scope.session.add(
        SummaryRunRow(
            id=run_id,
            summary_id=summary_id,
            request_id=str(request.request_id),
            payload_json=value.model_dump_json(),
        )
    )
    scope.session.add(
        JobRow(
            id=run_id,
            user_id=scope.user.id,
            kind="summary_preview",
            status="queued",
            payload_json=value.model_dump_json(),
            deduplication_key=f"summary:{run_id}",
        )
    )
    await record_ingestion_event(scope, "summary.preview.queued", run_id)
    return value
