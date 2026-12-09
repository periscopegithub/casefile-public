from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.dataset_contracts import DatasetRevision, DatasetUpload, PreviewResult
from harbor.dataset_parser import DatasetError, parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, historical_version, preview_digest
from harbor.dataset_records import (
    IngestionSession,
    get_dataset,
    get_mapping,
    get_revision,
    get_upload,
    read_upload,
)
from harbor.dataset_rows import DatasetRevisionRow, DatasetUploadRow
from harbor.join_contracts import (
    JoinReference,
    JoinStep,
    ReferenceManifest,
    ReferenceRecord,
    ReferenceSnapshot,
)
from harbor.join_snapshot import reference_digest
from harbor.pipeline_contracts import PipelineVersion


def eligible_reference(revision: DatasetRevision) -> bool:
    return (
        revision.status == "approved"
        and revision.reference_manifest is None
        and revision.engine_version in {None, "1"}
        and (revision.pipeline_run is None or revision.pipeline_run.join is None)
    )


async def reference_visible(scope: IngestionSession, upload: DatasetUpload) -> bool:
    """A join reads every reference row, so the viewer must see the whole reference."""
    from harbor.source_datasets import reference_upload_visible

    return await reference_upload_visible(scope.session, scope.visibility, upload.id)


async def resolve_reference(scope: IngestionSession, reference: JoinReference) -> ReferenceSnapshot:
    from harbor.pipeline_routes import get_pipeline_version
    from harbor.quality_guard import quality_blocked
    from harbor.quality_store import get_quality_policy

    dataset = await get_dataset(scope.session, reference.dataset_id)
    row = await get_revision(scope.session, dataset, reference.revision_id)
    revision = DatasetRevision.model_validate_json(row.payload_json)
    if dataset.kind != "object" or not eligible_reference(revision):
        raise HTTPException(422, "Reference requires an approved E6/E8 object revision")
    if revision.dataset_id != dataset.id or revision.id != row.id:
        raise DatasetError("Reference revision scope mismatch")
    upload = await get_upload(scope.session, dataset, revision.upload_id)
    if not await reference_visible(scope, upload):
        raise HTTPException(404, "Revision not found")
    if upload.source_sha256 != revision.source_sha256:
        raise DatasetError("Reference source binding mismatch")
    parsed = parse_upload(read_upload(scope.settings, upload), upload.format)
    ontology = scope.workspace.ontology
    if ontology is None:
        raise DatasetError("Reference requires existing ontology definitions")
    pipeline = (
        await get_pipeline_version(scope.session, revision.pipeline) if revision.pipeline else None
    )
    if pipeline and (
        pipeline.engine_version != "1" or any(step.op == "join" for step in pipeline.steps)
    ):
        raise DatasetError("Join-derived references are not supported")
    context = PreviewContext(
        dataset=dataset,
        upload=upload,
        mapping=await get_mapping(scope.session, dataset, revision.mapping_version),
        ontology=ontology,
        identities=[],
        pipeline=pipeline,
        quality_policy=await get_quality_policy(
            scope.session, dataset, revision.quality_policy_version
        )
        if revision.quality_policy_version is not None
        else None,
        type_version=historical_version(revision, dataset),
    )
    if "$display_name" in context.mapping.properties.values():
        raise DatasetError("Reference property collides with reserved $display_name field")
    stored = PreviewResult.model_validate_json(row.preview_json)
    if (
        stored.errors
        or preview_digest(context, stored, revision.expected_version) != revision.preview_digest
    ):
        raise DatasetError("Reference preview integrity mismatch")
    replay = build_preview(context, parsed)
    if (
        replay.errors
        or replay.records != stored.records
        or replay.pipeline_run != stored.pipeline_run
        or replay.transformed != stored.transformed
        or (pipeline.engine_version if pipeline else None) != revision.engine_version
        or (replay.pipeline_run.output_sha256 if replay.pipeline_run else None)
        != revision.output_sha256
        or replay.pipeline_run != revision.pipeline_run
        or replay.quality_report != stored.quality_report
        or replay.quality_report != revision.quality_report
        or quality_blocked(replay.quality_report)
    ):
        raise DatasetError("Reference replay integrity mismatch")
    source_rows = {item.number: item for item in parsed.rows}
    records: list[ReferenceRecord] = []
    seen: set[str] = set()
    for item in stored.records:
        raw = source_rows.get(item.row_number)
        if raw is None or raw.locator != item.locator or item.source_id in seen:
            raise DatasetError("Reference row identity or locator mismatch")
        seen.add(item.source_id)
        records.append(
            ReferenceRecord(
                source_id=item.source_id,
                row_number=item.row_number,
                locator=item.locator,
                values={"$display_name": item.name, **item.properties},
                raw_values=raw.values,
            )
        )
    fields = sorted({"$display_name", *context.mapping.properties.values()})
    manifest = ReferenceManifest(
        dataset_id=dataset.id,
        revision_id=revision.id,
        source_sha256=revision.source_sha256,
        mapping_version=revision.mapping_version,
        pipeline_id=revision.pipeline.pipeline_id if revision.pipeline else None,
        pipeline_version=revision.pipeline.version if revision.pipeline else None,
        engine_version=revision.engine_version,
        output_sha256=revision.output_sha256,
        snapshot_sha256="0" * 64,
    )
    snapshot = ReferenceSnapshot(manifest=manifest, fields=fields, rows=records)
    return snapshot.model_copy(
        update={
            "manifest": manifest.model_copy(update={"snapshot_sha256": reference_digest(snapshot)})
        }
    )


async def resolve_pipeline_reference(
    scope: IngestionSession, pipeline: PipelineVersion | None
) -> ReferenceSnapshot | None:
    if pipeline is None:
        return None
    joins = [step for step in pipeline.steps if isinstance(step, JoinStep)]
    if not joins:
        return None
    if len(joins) != 1:
        raise DatasetError("A pipeline may contain only one join")
    snapshot = await resolve_reference(scope, joins[0].reference)
    if not set(joins[0].outputs).issubset(snapshot.fields):
        raise DatasetError("Join selects unknown reference fields")
    return snapshot


async def reference_source(session: AsyncSession, reference: ReferenceSnapshot | None) -> str:
    if reference is None:
        return ""
    source = await session.scalar(
        select(DatasetUploadRow.data_source_id)
        .join(DatasetRevisionRow, DatasetRevisionRow.upload_id == DatasetUploadRow.id)
        .where(DatasetRevisionRow.id == reference.manifest.revision_id)
    )
    if source is None:
        raise DatasetError("Reference revision is unavailable")
    return source
