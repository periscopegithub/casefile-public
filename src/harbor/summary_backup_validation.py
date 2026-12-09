from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, assert_never

from harbor.dataset_backup_validation import require_unique
from harbor.import_backup import MaintenanceError
from harbor.maintenance_contracts import BackupJob
from harbor.property_backup import decision_time
from harbor.summary_backup import DECISION_FIELDS, INITIAL_FIELDS, OUTPUT_FIELDS, BackupSummaryRun
from harbor.summary_contracts import SUMMARY_ENGINE_VERSION
from harbor.summary_review import BINDING_FIELDS, publication_sha256
from harbor.summary_run_contracts import SummaryDecision, SummaryRun, canonical_sha256

if TYPE_CHECKING:
    from harbor.maintenance import Backup


def validate_job(run: SummaryRun, job: BackupJob) -> None:
    initial = SummaryRun.model_validate_json(job.payload_json)
    if (
        (job.id, job.kind, job.user_id, job.deduplication_key)
        != (run.id, "summary_preview", run.created_by, f"summary:{run.id}")
        or run.job_id != run.id
        or initial.status != "queued"
        or initial.errors
        or initial.model_dump(include=set(INITIAL_FIELDS))
        != run.model_dump(include=set(INITIAL_FIELDS))
        or any(initial.model_dump(include=set(OUTPUT_FIELDS | DECISION_FIELDS)).values())
    ):
        raise MaintenanceError("Summary job initial input or scope mismatch")
    match run.status:
        case "ready" | "published":
            valid = job.status == "completed" and run.result is not None and not run.errors
        case "rejected":
            valid = job.status == ("completed" if run.result is not None else "failed")
        case "blocked" | "failed":
            valid = job.status == "failed" and bool(run.errors)
        case "cancelled":
            valid = job.status == "cancelled"
        case "queued" | "running":
            valid = job.status in {"failed", "cancelled"}
        case unreachable:
            assert_never(unreachable)
    if not valid:
        raise MaintenanceError("Summary run and terminal job status differ")
    if run.result is None:
        if any(run.model_dump(include=set(OUTPUT_FIELDS)).values()):
            raise MaintenanceError("Summary without a result contains unreviewed source content")
    elif run.status not in {"ready", "published", "rejected"} or run.errors:
        raise MaintenanceError("Unfinished summary contains computed source content")


def validate_decisions(archive: Backup) -> None:
    runs = {item.run.id: item for item in archive.summary_runs}
    occupied = (
        {
            item.revision.applied_version
            for item in archive.dataset_revisions
            if item.revision.status == "approved"
        }
        | {
            proposal.expected_version + 1
            for workspace in archive.workspaces
            for proposal in workspace.proposals
            if proposal.status == "approved"
        }
        | {a.applied_version for a in archive.quality_policy_activations}
    )
    for item in archive.summary_runs:
        run = item.run
        if run.status not in {"published", "rejected"}:
            if (
                any(run.model_dump(include=set(DECISION_FIELDS)).values())
                or item.publication_sha256
            ):
                raise MaintenanceError("Unreviewed summary has decision metadata")
            continue
        if not (run.reviewed_by and run.reviewed_at and run.decision_request_id):
            raise MaintenanceError("Reviewed summary lacks decision metadata")
        if decision_time(run.reviewed_at) < decision_time(run.created_at):
            raise MaintenanceError("Summary decision predates its run")
        request = SummaryDecision.model_validate(
            {
                **run.model_dump(include=set(BINDING_FIELDS)),
                "request_id": run.decision_request_id,
                "acknowledged": True,
            }
        )
        if run.decision_sha256 != canonical_sha256(
            {
                "approve": run.status == "published",
                "request": request.model_dump(mode="json"),
            }
        ):
            raise MaintenanceError("Summary decision binding mismatch")
        operation = "summary.rejected"
        if run.status == "published":
            original = runs.get(run.publication_id or "")
            digest = publication_sha256(run)
            if (
                original is None
                or original.run.status != "published"
                or (
                    original.run.publication_id != original.run.id
                    or original.publication_sha256 != digest
                    or publication_sha256(original.run) != digest
                    or original.run.applied_version != run.applied_version
                    or decision_time(original.run.reviewed_at) > decision_time(run.reviewed_at)
                )
            ):
                raise MaintenanceError("Summary publication history binding mismatch")
            operation = "summary.publication.reused"
            if run.publication_id == run.id:
                operation = "summary.published"
                if (
                    item.publication_sha256 != digest
                    or run.applied_version is None
                    or run.applied_version != run.expected_version + 1
                    or run.applied_version > archive.workspaces[0].meta.version
                    or run.applied_version in occupied
                ):
                    raise MaintenanceError(
                        "Summary publication workspace version or binding mismatch"
                    )
                occupied.add(run.applied_version)
            elif item.publication_sha256 is not None:
                raise MaintenanceError("Reused summary publication owns a duplicate binding")
        elif run.publication_id or run.applied_version is not None or item.publication_sha256:
            raise MaintenanceError("Rejected summary has publication metadata")
        if not any(
            event.operation == operation
            and event.target_id == run.id
            and event.actor == run.reviewed_by
            and event.outcome == "success"
            for event in archive.workspaces[0].audit
        ):
            raise MaintenanceError("Summary decision has no matching audit event")


def validate_summaries(archive: Backup, files: Mapping[str, bytes]) -> None:
    """Validate summaries after ingestion provenance, before writing any restored state."""
    datasets = {dataset.id: dataset for dataset in archive.datasets}
    summaries = {summary.id for summary in archive.summaries}
    versions = {(v.summary_id, v.version): v for v in archive.summary_versions}
    revisions = {r.revision.id: r for r in archive.dataset_revisions}
    jobs = {job.id: job for job in archive.jobs}
    for values in (
        archive.summaries,
        archive.summary_versions,
        [i.run for i in archive.summary_runs],
    ):
        require_unique([(str(v.request_id),) for v in values])
    require_unique([(v.id,) for v in archive.summaries])
    require_unique([(v.summary_id, str(v.version)) for v in archive.summary_versions])
    require_unique([(i.run.id,) for i in archive.summary_runs])
    require_unique([(i.run.job_id,) for i in archive.summary_runs])
    require_unique(
        [
            (str(i.run.decision_request_id),)
            for i in archive.summary_runs
            if i.run.decision_request_id is not None
        ]
    )
    require_unique(
        [(i.publication_sha256,) for i in archive.summary_runs if i.publication_sha256 is not None]
    )
    if archive.summaries and not archive.workspaces:
        raise MaintenanceError("Summary references a missing workspace")
    for version in archive.summary_versions:
        if (
            version.summary_id not in summaries
            or version.dataset_id not in datasets
            or version.engine_version != SUMMARY_ENGINE_VERSION
        ):
            raise MaintenanceError("Summary version scope or engine is invalid")
    for item in archive.summary_runs:
        run = item.run
        version = versions.get((run.summary_id, run.definition_version))
        revision = revisions.get(run.input_revision_id)
        dataset = datasets.get(run.dataset_id)
        if (
            version is None
            or revision is None
            or dataset is None
            or (
                dataset.kind != "object"
                or revision.revision.status != "approved"
                or revision.revision.dataset_id != run.dataset_id
                or version.dataset_id != run.dataset_id
                or run.definition_sha256 != canonical_sha256(version.model_dump(mode="json"))
                or run.engine_version != version.engine_version
                or run.expected_version > archive.workspaces[0].meta.version
                or revision.revision.applied_version is None
                or revision.revision.applied_version > run.expected_version
            )
        ):
            raise MaintenanceError("Summary definition or approved input binding mismatch")
        job = jobs.get(run.job_id)
        if job is None:
            raise MaintenanceError("Summary preview job is missing")
        validate_job(run, job)
        if run.result is not None:
            validate_result(archive, item, files)
    if {job.id for job in archive.jobs if job.kind == "summary_preview"} != {
        item.run.job_id for item in archive.summary_runs
    }:
        raise MaintenanceError("Summary job has no matching run")
    validate_decisions(archive)


def validate_result(archive: Backup, item: BackupSummaryRun, files: Mapping[str, bytes]) -> None:
    from harbor.summary_backup import archived_summary_input
    from harbor.summary_engine import SummaryError, calculate_summary

    run = item.run
    version = next(
        v
        for v in archive.summary_versions
        if (v.summary_id, v.version) == (run.summary_id, run.definition_version)
    )
    source = archived_summary_input(archive, run, files)
    try:
        result = calculate_summary(version, source.records, source.properties)
    except SummaryError as exc:
        raise MaintenanceError("Archived summary cannot be recomputed") from exc
    if (
        run.input_manifest != source.manifest
        or run.source_rows != tuple(source.lineage)
        or run.input_quality_report != source.revision.quality_report
        or run.input_acknowledged_warning_ids != tuple(source.revision.acknowledged_warning_ids)
        or run.manifest_sha256 != canonical_sha256(source.manifest.model_dump(mode="json"))
        or run.source_lineage_sha256
        != canonical_sha256([row.model_dump(mode="json") for row in source.lineage])
        or run.result != result
        or run.result_sha256 != result.result_sha256
        or run.lineage_sha256 != result.lineage_sha256
    ):
        raise MaintenanceError(
            "Summary result, lineage or input differs from archived approved sources"
        )
