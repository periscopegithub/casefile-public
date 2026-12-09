from uuid import uuid4

import pytest
from dataset_backup_fixture import history_backup

from harbor.maintenance import Backup, MaintenanceError
from harbor.maintenance_contracts import BackupJob
from harbor.summary_backup import BackupSummaryRun
from harbor.summary_contracts import CountMeasure, Summary, SummaryVersion
from harbor.summary_run_contracts import SummaryRun, canonical_sha256


def queued_history() -> Backup:
    archive = history_backup()
    summary = Summary(
        id="headcount",
        name="Headcount",
        request_id=uuid4(),
        created_by="reviewer",
        created_at="2026-09-26T00:00:00+00:00",
    )
    version = SummaryVersion(
        summary_id=summary.id,
        version=1,
        dataset_id="people",
        measures=(CountMeasure(op="count", name="people"),),
        request_id=uuid4(),
        created_by="reviewer",
        created_at=summary.created_at,
    )
    run = SummaryRun(
        id="count-run",
        job_id="count-run",
        summary_id=summary.id,
        dataset_id="people",
        definition_version=1,
        input_revision_id="revision-1",
        expected_version=archive.workspaces[0].meta.version,
        request_id=uuid4(),
        status="queued",
        definition_sha256=canonical_sha256(version.model_dump(mode="json")),
        engine_version="1",
        created_by="reviewer",
        created_at=summary.created_at,
    )
    job = BackupJob(
        id=run.job_id,
        user_id="reviewer",
        kind="summary_preview",
        status="cancelled",
        payload_json=run.model_dump_json(),
        created_at=run.created_at,
        attempts=0,
        error=None,
        deduplication_key=f"summary:{run.id}",
    )
    return archive.model_copy(
        update={
            "summaries": [summary],
            "summary_versions": [version],
            "summary_runs": [BackupSummaryRun(run=run)],
            "jobs": [*archive.jobs, job],
        }
    )


@pytest.mark.parametrize("field", ["summaries", "summary_versions", "summary_runs"])
@pytest.mark.parametrize("version", range(2, 12))
def test_old_formats_reject_summary_catalogs(field: str, version: int) -> None:
    values = queued_history().model_dump()
    values = {
        name: value
        for name, value in values.items()
        if name
        in {
            "workspaces",
            "memberships",
            "files",
            "model_usage",
            field,
        }
    }
    values.update(version=version, jobs=[])
    with pytest.raises(MaintenanceError, match="format 12"):
        Backup.model_validate(values)


def test_cancelled_initial_run_remains_valid() -> None:
    from harbor.summary_backup_validation import validate_summaries

    archive = queued_history()
    validate_summaries(archive, {})


@pytest.mark.parametrize(
    "corruption",
    [
        "parent",
        "definition",
        "dataset",
        "revision",
        "input_unapproved",
        "version_hash",
        "engine",
        "job_missing",
        "job_scope",
        "job_input",
        "job_status",
        "initial_result",
        "unreviewed_source",
        "duplicate",
        "future_version",
    ],
)
def test_summary_catalog_and_job_integrity(corruption: str) -> None:
    from harbor.summary_backup_validation import validate_summaries

    archive = queued_history()
    run = archive.summary_runs[0].run
    changes = {
        "parent": {"summary_id": "missing"},
        "definition": {"definition_version": 99},
        "dataset": {"dataset_id": "missing"},
        "revision": {"input_revision_id": "missing"},
        "version_hash": {"definition_sha256": "0" * 64},
        "engine": {"engine_version": "future"},
        "future_version": {"expected_version": 999},
    }
    run = run.model_copy(update=changes.get(corruption, {}))
    if corruption == "input_unapproved":
        item = archive.dataset_revisions[0]
        archive = archive.model_copy(
            update={
                "dataset_revisions": [
                    item.model_copy(
                        update={"revision": item.revision.model_copy(update={"status": "ready"})}
                    ),
                    *archive.dataset_revisions[1:],
                ]
            }
        )
    if corruption == "job_missing":
        archive = archive.model_copy(update={"jobs": archive.jobs[:-1]})
    if corruption in {"job_scope", "job_status", "job_input", "initial_result"}:
        job = archive.jobs[-1]
        initial = run.model_copy(
            update={
                "input_revision_id": "revision-2"
                if corruption == "job_input"
                else run.input_revision_id,
                "result_sha256": "0" * 64 if corruption == "initial_result" else None,
            }
        )
        job = job.model_copy(
            update={
                "user_id": "foreign" if corruption == "job_scope" else job.user_id,
                "status": "completed" if corruption == "job_status" else job.status,
                "payload_json": initial.model_dump_json(),
            }
        )
        archive = archive.model_copy(update={"jobs": [*archive.jobs[:-1], job]})
    if corruption == "unreviewed_source":
        run = run.model_copy(update={"manifest_sha256": "0" * 64})
    wrapped = BackupSummaryRun(run=run)
    archive = archive.model_copy(
        update={
            "summary_runs": [wrapped, wrapped] if corruption == "duplicate" else [wrapped],
        }
    )
    with pytest.raises(MaintenanceError):
        validate_summaries(archive, {})
