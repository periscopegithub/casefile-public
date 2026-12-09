from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Final

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.import_backup import MaintenanceError
from harbor.maintenance_contracts import BackupJob
from harbor.schemas import Contract
from harbor.summary_contracts import Digest, Summary, SummaryVersion
from harbor.summary_rows import SummaryRow, SummaryRunRow, SummaryVersionRow
from harbor.summary_run_contracts import SummaryRun
from harbor.summary_snapshot_build import SummaryInput

if TYPE_CHECKING:
    from harbor.maintenance import Backup

INITIAL_FIELDS: Final = frozenset(
    {
        "id",
        "summary_id",
        "dataset_id",
        "job_id",
        "definition_version",
        "input_revision_id",
        "expected_version",
        "request_id",
        "definition_sha256",
        "engine_version",
        "created_by",
        "created_at",
    }
)
OUTPUT_FIELDS: Final = frozenset(
    {
        "input_manifest",
        "input_quality_report",
        "input_acknowledged_warning_ids",
        "manifest_sha256",
        "source_rows",
        "source_lineage_sha256",
        "result",
        "result_sha256",
        "lineage_sha256",
    }
)
DECISION_FIELDS: Final = frozenset(
    {
        "reviewed_by",
        "reviewed_at",
        "decision_request_id",
        "decision_sha256",
        "publication_id",
        "applied_version",
    }
)


class BackupSummaryRun(Contract):
    run: SummaryRun
    publication_sha256: Digest | None = None


class SummaryArchive(Contract):
    summaries: list[Summary] = Field(default_factory=list)
    summary_versions: list[SummaryVersion] = Field(default_factory=list)
    summary_runs: list[BackupSummaryRun] = Field(default_factory=list)


def validate_summary_format(
    archive: SummaryArchive, version: int, jobs: Sequence[BackupJob]
) -> None:
    if version < 12 and (
        archive.summaries
        or archive.summary_versions
        or archive.summary_runs
        or any(job.kind == "summary_preview" for job in jobs)
    ):
        raise MaintenanceError("Summary content requires backup format 12")


async def export_summaries(session: AsyncSession) -> SummaryArchive:
    return SummaryArchive(
        summaries=[
            Summary.model_validate_json(row.payload_json)
            for row in await session.scalars(
                select(SummaryRow).order_by(
                    SummaryRow.id,
                )
            )
        ],
        summary_versions=[
            SummaryVersion.model_validate_json(row.payload_json)
            for row in await session.scalars(
                select(SummaryVersionRow).order_by(
                    SummaryVersionRow.summary_id,
                    SummaryVersionRow.version,
                )
            )
        ],
        summary_runs=[
            BackupSummaryRun(
                run=SummaryRun.model_validate_json(row.payload_json),
                publication_sha256=row.publication_sha256,
            )
            for row in await session.scalars(
                select(SummaryRunRow).order_by(
                    SummaryRunRow.id,
                )
            )
        ],
    )


async def restore_summaries(session: AsyncSession, archive: SummaryArchive) -> None:
    for summary in archive.summaries:
        session.add(
            SummaryRow(
                id=summary.id,
                request_id=str(summary.request_id),
                payload_json=summary.model_dump_json(),
            )
        )
    await session.flush()
    for version in archive.summary_versions:
        session.add(
            SummaryVersionRow(
                summary_id=version.summary_id,
                version=version.version,
                request_id=str(version.request_id),
                payload_json=version.model_dump_json(),
            )
        )
    await session.flush()
    for item in archive.summary_runs:
        run = item.run
        session.add(
            SummaryRunRow(
                id=run.id,
                summary_id=run.summary_id,
                request_id=str(run.request_id),
                decision_request_id=str(run.decision_request_id)
                if run.decision_request_id
                else None,
                publication_sha256=item.publication_sha256,
                payload_json=run.model_dump_json(),
            )
        )
    await session.flush()


def archived_summary_input(
    archive: Backup, run: SummaryRun, files: Mapping[str, bytes]
) -> SummaryInput:
    from harbor.dataset_backup_provenance import identities_at_version
    from harbor.dataset_parser import DatasetError
    from harbor.dataset_preview import PreviewContext, historical_version
    from harbor.join_backup import archived_reference
    from harbor.pipeline_backup_validation import revision_pipeline
    from harbor.quality_backup_validation import revision_quality
    from harbor.summary_snapshot_build import (
        SummaryReferenceInput,
        SummarySnapshotInput,
        build_summary_input,
    )

    datasets = {d.id: d for d in archive.datasets}
    uploads = {u.id: u for u in archive.dataset_uploads}
    mappings = {(m.dataset_id, m.version): m for m in archive.dataset_mappings}
    revisions = {r.revision.id: r for r in archive.dataset_revisions}
    try:
        item = revisions[run.input_revision_id]
        revision, workspace = item.revision, archive.workspaces[0]
        if workspace.ontology is None:
            raise MaintenanceError("Summary input ontology is missing")
        pipeline = revision_pipeline(archive, revision)
        reference = archived_reference(archive, pipeline, workspace, files)
        context = PreviewContext(
            dataset=datasets[run.dataset_id],
            upload=uploads[revision.upload_id],
            mapping=mappings[(run.dataset_id, revision.mapping_version)],
            ontology=workspace.ontology,
            identities=identities_at_version(archive, revision.expected_version),
            pipeline=pipeline,
            reference=reference,
            quality_policy=revision_quality(archive, revision),
            type_version=historical_version(revision, datasets[run.dataset_id]),
        )
        ref_input = None
        if reference is not None:
            ref = reference.manifest
            ref_revision = revisions[ref.revision_id].revision
            ref_input = SummaryReferenceInput(
                snapshot=reference,
                upload=uploads[ref_revision.upload_id],
                raw=files[ref.source_sha256],
                mapping=mappings[(ref.dataset_id, ref.mapping_version)],
                pipeline=revision_pipeline(archive, ref_revision),
            )
        return build_summary_input(
            SummarySnapshotInput(
                context=context,
                revision=revision,
                stored=item.preview,
                raw=files[revision.source_sha256],
                reference=ref_input,
            )
        )
    except (KeyError, IndexError, DatasetError) as exc:
        raise MaintenanceError("Summary archived source is missing or invalid") from exc
