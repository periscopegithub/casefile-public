from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from test_chat_backup import read_backup, restore_settings
from test_trigger_engine import evaluate, set_crates
from trigger_support import armed
from type_change_support import BASE, shipping

from harbor.config import Settings
from harbor.database import Database
from harbor.import_backup import MaintenanceError
from harbor.maintenance import Envelope, export_backup, import_backup
from harbor.trigger_backup import stand_down

pytestmark = pytest.mark.anyio
_ = (shipping, restore_settings)


def write_backup(path: Path, payload: str) -> None:
    path.write_text(
        Envelope(payload=payload, sha256=sha256(payload.encode()).hexdigest()).model_dump_json()
    )


async def rows(settings: Settings, sql: str) -> list[tuple]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return [tuple(r) for r in await session.execute(text(sql))]
    finally:
        await database.close()


async def fired_backup(client: httpx.AsyncClient, settings: Settings) -> Path:
    await armed(client)
    await set_crates(settings, "S1", 150)
    assert await evaluate(settings) == 1
    destination = settings.data_dir / "triggers.json"
    await export_backup(settings, destination)
    return destination


async def test_triggers_round_trip_and_come_back_inactive(
    shipping: None, client: httpx.AsyncClient, settings: Settings, restore_settings: Settings
) -> None:
    # Given an active trigger that has fired once
    archive = await fired_backup(client, settings)
    snapshot = read_backup(archive)
    assert snapshot.version == 25
    assert [t.definition.id for t in snapshot.trigger_versions] == ["flag_high_value"]
    assert [f.outcome for f in snapshot.trigger_firings] == ["approved"]
    # When it is restored into an empty database
    await import_backup(restore_settings, archive)
    # Then the trigger, its history and its firing are back, inactive until re-activated
    states = await rows(restore_settings, "SELECT status, active_version FROM trigger_states")
    assert states == [("inactive", None)]
    activations = await rows(
        restore_settings,
        "SELECT version, previous_version, actor FROM trigger_activations ORDER BY seq",
    )
    assert activations == [(1, None, "approver"), (None, 1, "system")]
    assert await rows(restore_settings, "SELECT outcome FROM trigger_firings") == [("approved",)]
    assert await rows(restore_settings, "SELECT count(*) FROM trigger_members") == [(0,)]
    # And the restored database exports and validates again
    again = restore_settings.data_dir / "again.json"
    await export_backup(restore_settings, again)
    assert read_backup(again).trigger_states[0].status == "inactive"


async def test_older_formats_and_tampered_archives(
    shipping: None, client: httpx.AsyncClient, settings: Settings, restore_settings: Settings
) -> None:
    archive = await fired_backup(client, settings)
    snapshot = read_backup(archive)
    relabelled = settings.data_dir / "relabelled.json"
    write_backup(relabelled, snapshot.model_dump_json().replace('"version":25', '"version":24'))
    with pytest.raises(MaintenanceError, match="Triggers need backup format 25"):
        await import_backup(restore_settings, relabelled)
    tampered = snapshot.model_copy(
        update={
            "trigger_firings": [
                f.model_copy(update={"version": 9}) for f in snapshot.trigger_firings
            ]
        }
    )
    broken = settings.data_dir / "tampered.json"
    write_backup(broken, tampered.model_dump_json())
    with pytest.raises(
        MaintenanceError, match="A trigger firing names a version not in the backup"
    ):
        await import_backup(restore_settings, broken)


async def test_older_backups_restore_without_triggers(
    shipping: None, settings: Settings, restore_settings: Settings
) -> None:
    destination = settings.data_dir / "plain.json"
    await export_backup(settings, destination)
    assert read_backup(destination).version < 25
    await import_backup(restore_settings, destination)
    assert await rows(restore_settings, "SELECT count(*) FROM trigger_states") == [(0,)]


async def test_standing_down_keeps_history_consistent(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await armed(client)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await stand_down(session, "restart")
    finally:
        await database.close()
    listed = (await client.get(f"{BASE}/triggers")).json()
    assert [(e["status"], e["active_version"]) for e in listed] == [("inactive", None)]
    destination = settings.data_dir / "after-stand-down.json"
    await export_backup(settings, destination)
    assert read_backup(destination).trigger_states[0].active_version is None
