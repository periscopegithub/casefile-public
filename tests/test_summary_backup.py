import pytest

from harbor.maintenance import Backup, MaintenanceError
from harbor.maintenance_contracts import BackupJob


def test_new_exports_use_format_twelve() -> None:
    snapshot = Backup(workspaces=[], jobs=[], files={}, model_usage={})
    assert snapshot.version == 21
    assert snapshot.summaries == snapshot.summary_versions == snapshot.summary_runs == []


@pytest.mark.parametrize("version", range(2, 12))
def test_historical_formats_default_to_empty_summaries(version: int) -> None:
    snapshot = Backup(version=version, workspaces=[], jobs=[], files={}, model_usage={})
    assert snapshot.version == version
    assert snapshot.summaries == snapshot.summary_versions == snapshot.summary_runs == []


@pytest.mark.parametrize("version", range(2, 12))
def test_old_formats_reject_summary_jobs(version: int) -> None:
    job = BackupJob(
        id="summary-run",
        user_id="reviewer",
        kind="summary_preview",
        status="cancelled",
        payload_json="{}",
        created_at="2026-09-26T00:00:00+00:00",
        attempts=0,
        error=None,
        deduplication_key="summary:summary-run",
    )
    with pytest.raises(MaintenanceError, match="format 12"):
        Backup(version=version, workspaces=[], jobs=[job], files={}, model_usage={})
