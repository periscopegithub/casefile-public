from pathlib import Path

import pytest
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite
from test_summary_backup_result import published_history

from harbor.config import Settings
from harbor.maintenance import MaintenanceError, export_backup, import_backup

pytestmark = pytest.mark.anyio


async def test_summary_restore_export_preserves_exact_history(
    tmp_path: Path,
    restore_settings: Settings,
) -> None:
    original = published_history()
    source, destination = tmp_path / "original.json", tmp_path / "restored.json"
    rewrite(source, original)
    await import_backup(restore_settings, source)
    await export_backup(restore_settings, destination)
    restored = read_backup(destination)
    assert restored.version == 21
    assert restored.summaries == original.summaries
    assert restored.summary_versions == original.summary_versions
    assert restored.summary_runs == original.summary_runs
    assert sorted(restored.jobs, key=lambda j: j.id) == sorted(original.jobs, key=lambda j: j.id)
    assert restored.files == original.files


async def test_invalid_source_restore_writes_no_evidence_or_tables(
    tmp_path: Path,
    restore_settings: Settings,
) -> None:
    from sqlalchemy import text

    from harbor.database import Database
    from harbor.summary_backup import BackupSummaryRun

    archive = published_history()
    item = archive.summary_runs[0]
    run = item.run.model_copy(update={"source_rows": ()})
    archive = archive.model_copy(
        update={
            "summary_runs": [
                BackupSummaryRun(
                    run=run,
                    publication_sha256=item.publication_sha256,
                )
            ]
        }
    )
    source = tmp_path / "tampered.json"
    rewrite(source, archive)
    with pytest.raises(MaintenanceError):
        await import_backup(restore_settings, source)
    assert not (restore_settings.data_dir / "evidence").exists()
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            assert await session.scalar(text("SELECT to_regclass('workspace_meta')")) is None
    finally:
        await database.close()


async def test_existing_backup_file_is_never_overwritten(
    tmp_path: Path,
    restore_settings: Settings,
) -> None:
    path = tmp_path / "existing.json"
    path.write_bytes(b"retained backup")
    with pytest.raises(MaintenanceError, match="already exists"):
        await export_backup(restore_settings, path)
    assert path.read_bytes() == b"retained backup"
