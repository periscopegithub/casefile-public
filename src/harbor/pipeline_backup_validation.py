from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from harbor.dataset_contracts import DatasetRevision, ParsedUpload
from harbor.dataset_preview import PreviewContext, build_preview
from harbor.import_backup import MaintenanceError
from harbor.join_contracts import JoinStep
from harbor.pipeline_contracts import PipelineVersion
from harbor.property_backup import snapshot_json
from harbor.schemas import Workspace

if TYPE_CHECKING:
    from harbor.dataset_backup import BackupDatasetRevision, DatasetArchive
    from harbor.dataset_backup_validation import ArchivedJob


def validate_pipeline_format(
    archive: DatasetArchive, version: int, jobs: Sequence[ArchivedJob]
) -> None:
    revisions = [item.revision for item in archive.dataset_revisions]
    revisions.extend(
        DatasetRevision.model_validate_json(job.payload_json)
        for job in jobs
        if job.kind == "dataset_preview"
    )
    if version < 10 and (
        any(
            v.engine_version == "2" or any(isinstance(s, JoinStep) for s in v.steps)
            for v in archive.pipeline_versions
        )
        or any(
            r.engine_version == "2"
            or r.reference_manifest is not None
            or (r.pipeline_run is not None and r.pipeline_run.join is not None)
            for r in revisions
        )
        or any(
            i.preview.pipeline_run is not None
            and (
                i.preview.pipeline_run.engine_version == "2"
                or i.preview.pipeline_run.join is not None
            )
            for i in archive.dataset_revisions
        )
    ):
        raise MaintenanceError("Join content requires backup format 10")
    if version >= 9:
        return
    if archive.pipelines or archive.pipeline_versions:
        raise MaintenanceError("Pipeline content requires backup format 9")
    if any(
        revision.pipeline is not None
        or revision.engine_version is not None
        or revision.output_sha256 is not None
        or revision.pipeline_run is not None
        or revision.transformed_sample_rows
        for revision in revisions
    ) or any(
        item.preview.pipeline_run is not None or item.preview.transformed is not None
        for item in archive.dataset_revisions
    ):
        raise MaintenanceError("Pipeline content requires backup format 9")


def validate_pipeline_catalog(archive: DatasetArchive, workspaces: Sequence[Workspace]) -> None:
    keys = [
        [(p.id,) for p in archive.pipelines],
        [(str(p.request_id),) for p in archive.pipelines],
        [(v.pipeline_id, str(v.version)) for v in archive.pipeline_versions],
        [(v.pipeline_id, str(v.request_id)) for v in archive.pipeline_versions],
    ]
    if any(len(values) != len(set(values)) for values in keys):
        raise MaintenanceError("Duplicate pipeline archive identifier or request")
    pipelines = {p.id for p in archive.pipelines}
    if archive.pipelines and not workspaces:
        raise MaintenanceError("Pipeline references a missing workspace")
    for version in archive.pipeline_versions:
        if version.pipeline_id not in pipelines or version.version < 1:
            raise MaintenanceError(
                "Pipeline version references a missing pipeline or invalid version"
            )
        if version.engine_version not in {"1", "2"}:
            raise MaintenanceError("Unsupported archived pipeline engine version")
        if version.engine_version == "1" and any(isinstance(s, JoinStep) for s in version.steps):
            raise MaintenanceError("Archived joins require engine 2")


def revision_pipeline(archive: DatasetArchive, revision: DatasetRevision) -> PipelineVersion | None:
    if revision.pipeline is None:
        return None
    version = next(
        (
            value
            for value in archive.pipeline_versions
            if (value.pipeline_id, value.version)
            == (revision.pipeline.pipeline_id, revision.pipeline.version)
        ),
        None,
    )
    if version is None:
        raise MaintenanceError("Revision references a missing or out-of-scope pipeline version")
    return version


def validate_pipeline_result(
    context: PreviewContext, item: BackupDatasetRevision, parsed: ParsedUpload
) -> None:
    revision, preview = item.revision, item.preview
    if context.pipeline is None:
        if (
            revision.engine_version is not None
            or revision.output_sha256 is not None
            or revision.pipeline_run is not None
            or revision.transformed_sample_rows
            or preview.pipeline_run is not None
            or preview.transformed is not None
        ):
            raise MaintenanceError("Pipeline result has no bound pipeline version")
        return
    if revision.engine_version not in {None, context.pipeline.engine_version}:
        raise MaintenanceError("Revision engine differs from its immutable pipeline version")
    if not revision.preview_digest:
        if (
            revision.pipeline_run is not None
            or revision.output_sha256 is not None
            or revision.transformed_sample_rows
            or preview.pipeline_run is not None
            or preview.transformed is not None
        ):
            raise MaintenanceError("Unpreviewed revision contains pipeline results")
        return
    rebuilt = build_preview(context, parsed)
    if context.reference is not None and snapshot_json(rebuilt) != snapshot_json(preview):
        raise MaintenanceError("Joined preview differs from both original sources")
    if (
        revision.engine_version != context.pipeline.engine_version
        or snapshot_json(preview.pipeline_run) != snapshot_json(rebuilt.pipeline_run)
        or snapshot_json(preview.transformed) != snapshot_json(rebuilt.transformed)
        or snapshot_json(revision.pipeline_run) != snapshot_json(rebuilt.pipeline_run)
        or revision.output_sha256
        != (rebuilt.pipeline_run.output_sha256 if rebuilt.pipeline_run else None)
        or [snapshot_json(row) for row in revision.transformed_sample_rows]
        != (
            [snapshot_json(row) for row in rebuilt.transformed.rows[:5]]
            if rebuilt.transformed
            else []
        )
        or (rebuilt.pipeline_run is None and not preview.errors)
    ):
        raise MaintenanceError(
            "Pipeline result differs from its immutable version and source bytes"
        )
