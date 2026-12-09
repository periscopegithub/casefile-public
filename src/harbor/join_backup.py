from collections.abc import Mapping

from harbor.dataset_backup import DatasetArchive
from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_parser import DatasetError, parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, historical_version, preview_digest
from harbor.import_backup import MaintenanceError
from harbor.join_contracts import JoinStep, ReferenceManifest, ReferenceRecord, ReferenceSnapshot
from harbor.join_snapshot import reference_digest
from harbor.pipeline_backup_validation import revision_pipeline
from harbor.pipeline_contracts import PipelineVersion
from harbor.quality_backup_validation import revision_quality
from harbor.schemas import Workspace


def archived_reference(
    archive: DatasetArchive,
    pipeline: PipelineVersion | None,
    workspace: Workspace,
    files: Mapping[str, bytes],
) -> ReferenceSnapshot | None:
    if pipeline is None:
        return None
    joins = [step for step in pipeline.steps if isinstance(step, JoinStep)]
    if not joins:
        return None
    if len(joins) != 1 or pipeline.engine_version != "2":
        raise MaintenanceError("Archived joins require one lookup and engine 2")
    join = joins[0]
    item = next(
        (
            value
            for value in archive.dataset_revisions
            if (value.revision.dataset_id, value.revision.id)
            == (join.reference.dataset_id, join.reference.revision_id)
        ),
        None,
    )
    if item is None:
        raise MaintenanceError("Join references a missing or out-of-scope approved revision")
    revision = item.revision
    if (
        revision.status != "approved"
        or revision.reference_manifest is not None
        or revision.engine_version not in {None, "1"}
        or (revision.pipeline_run is not None and revision.pipeline_run.join is not None)
    ):
        raise MaintenanceError("Join reference must be an approved E6/E8 revision")
    dataset = next((d for d in archive.datasets if d.id == revision.dataset_id), None)
    upload = next(
        (u for u in archive.dataset_uploads if u.id == revision.upload_id),
        None,
    )
    mapping = next(
        (
            m
            for m in archive.dataset_mappings
            if (m.dataset_id, m.version) == (revision.dataset_id, revision.mapping_version)
        ),
        None,
    )
    if dataset is None or dataset.kind != "object" or upload is None or mapping is None:
        raise MaintenanceError("Join reference has missing or invalid object dataset inputs")
    if "$display_name" in mapping.properties.values():
        raise MaintenanceError("Reference property collides with reserved $display_name field")
    if upload.dataset_id != dataset.id or upload.source_sha256 != revision.source_sha256:
        raise MaintenanceError("Join reference upload scope or source hash mismatch")
    if workspace.ontology is None:
        raise MaintenanceError("Join reference requires ontology definitions")
    reference_pipeline = revision_pipeline(archive, revision)
    if reference_pipeline is not None and (
        reference_pipeline.engine_version != "1"
        or any(isinstance(step, JoinStep) for step in reference_pipeline.steps)
    ):
        raise MaintenanceError("Join-derived reference recipes are unsupported")
    context = PreviewContext(
        dataset,
        upload,
        mapping,
        workspace.ontology,
        [],
        pipeline=reference_pipeline,
        quality_policy=revision_quality(archive, revision),
        type_version=historical_version(revision, dataset),
    )
    try:
        parsed = parse_upload(files[revision.source_sha256], upload.format)
    except (KeyError, DatasetError) as exc:
        raise MaintenanceError("Join reference original source is missing or invalid") from exc
    replay = build_preview(context, parsed)
    if (
        replay.errors
        or item.preview.errors
        or replay.records != item.preview.records
        or replay.pipeline_run != item.preview.pipeline_run
        or replay.transformed != item.preview.transformed
        or replay.pipeline_run != revision.pipeline_run
        or (reference_pipeline.engine_version if reference_pipeline else None)
        != revision.engine_version
        or (replay.pipeline_run.output_sha256 if replay.pipeline_run else None)
        != revision.output_sha256
        or preview_digest(context, item.preview, revision.expected_version)
        != revision.preview_digest
    ):
        raise MaintenanceError("Join reference preview differs from original source replay")
    rows = {row.number: row for row in parsed.rows}
    records: list[ReferenceRecord] = []
    for record in replay.records:
        raw = rows.get(record.row_number)
        if raw is None or raw.locator != record.locator:
            raise MaintenanceError("Join reference row locator mismatch")
        records.append(
            ReferenceRecord(
                source_id=record.source_id,
                row_number=record.row_number,
                locator=record.locator,
                values={"$display_name": record.name, **record.properties},
                raw_values=raw.values,
            )
        )
    fields = sorted({"$display_name", *mapping.properties.values()})
    if not set(join.outputs).issubset(fields):
        raise MaintenanceError("Join selects unknown reference fields")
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
            "manifest": manifest.model_copy(
                update={
                    "snapshot_sha256": reference_digest(snapshot),
                }
            )
        }
    )


def validate_reference_binding(
    archive: DatasetArchive, revision: DatasetRevision, reference: ReferenceSnapshot | None
) -> None:
    if reference is None:
        if revision.reference_manifest is not None:
            raise MaintenanceError("Reference manifest has no bound join recipe")
        return
    if revision.reference_manifest != reference.manifest:
        raise MaintenanceError("Join reference manifest differs from original source replay")
    approved = next(
        item.revision
        for item in archive.dataset_revisions
        if item.revision.id == reference.manifest.revision_id
    )
    if approved.applied_version is None or approved.applied_version > revision.expected_version:
        raise MaintenanceError("Join predates its approved reference revision")
