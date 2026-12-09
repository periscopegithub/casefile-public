from hashlib import sha256

import pytest
from admin_test_support import AdminHarness
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings

from harbor.config import Settings
from harbor.database import WORKSPACE_ID, Database, JobRow, WorkspaceMetaRow
from harbor.import_backup import MaintenanceError
from harbor.jobs import claim_job
from harbor.maintenance import Backup, export_backup, import_backup
from harbor.maintenance_contracts import Envelope

pytest_plugins = ["admin_test_support"]
pytestmark = pytest.mark.anyio


async def test_format18_roundtrip_preserves_terminal_test_without_readiness(
    admin_harness: AdminHarness,
    restore_settings: Settings,
) -> None:
    harness = admin_harness
    job = await harness.enqueue()
    await harness.run()
    path = harness.settings.data_dir / "admin-backup.json"
    await export_backup(harness.settings, path)
    snapshot = read_backup(path)
    assert snapshot.version == 21
    assert snapshot.jobs[0].kind == "admin_test"
    await import_backup(restore_settings, path)
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            restored = await session.get(JobRow, job.id)
            assert restored and restored.status == "completed"
            assert restored.payload_json == snapshot.jobs[0].payload_json
        assert await claim_job(database.sessions, restore_settings) is None
        assert (restore_settings.data_dir / "personal-reconnect-required").exists()
    finally:
        await database.close()


@pytest.mark.parametrize("version", range(2, 19))
async def test_restores_formats_two_through_seventeen(
    settings: Settings,
    restore_settings: Settings,
    version: int,
) -> None:
    path = settings.data_dir / "legacy.json"
    await export_backup(settings, path)
    snapshot = read_backup(path)
    payload = snapshot.model_copy(update={"version": version}).model_dump_json()
    path.write_text(
        Envelope(payload=payload, sha256=sha256(payload.encode()).hexdigest()).model_dump_json()
    )
    await import_backup(restore_settings, path)
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            assert await session.get(WorkspaceMetaRow, WORKSPACE_ID) is not None
    finally:
        await database.close()


async def test_legacy_version_rejects_administrator_job(admin_harness: AdminHarness) -> None:
    job = await admin_harness.enqueue()
    await admin_harness.client.post(f"/api/personal-ai/tests/{job.id}/cancel")
    path = admin_harness.settings.data_dir / "admin-backup.json"
    await export_backup(admin_harness.settings, path)
    snapshot = read_backup(path)
    with pytest.raises(MaintenanceError, match="format 18"):
        Backup.model_validate(snapshot.model_dump() | {"version": 17})
