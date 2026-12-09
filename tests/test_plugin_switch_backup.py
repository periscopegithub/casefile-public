import httpx
import pytest
from sqlalchemy import text
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_organisation_ai import ADMIN, grant, organisation, people
from test_organisation_ai import org as org
from test_personal_workflow import connection as connection
from test_plugin_switch_runtime import change

from harbor.config import Settings
from harbor.database import WORKSPACE_ID, Database, WorkspaceMetaRow
from harbor.import_backup import MaintenanceError
from harbor.maintenance import Backup, export_backup, import_backup
from harbor.plugin_switch_rows import PluginSwitchRow

pytestmark = pytest.mark.anyio


async def test_format19_restores_scoped_switches_revision_and_activity(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    restore_settings: Settings,
) -> None:
    config, clients = org
    switched = await change(clients["admin"], "tool-case-timeline", False)
    assert switched.status_code == 200
    path = config.data_dir / "plugins.json"

    await export_backup(config, path)
    await import_backup(restore_settings, path)

    snapshot = read_backup(path)
    assert snapshot.version == 21
    restored_config = organisation(restore_settings)
    await grant(restored_config, ADMIN, "investigator")
    async with people(restored_config) as restored:
        description = await restored["admin"].get("/api/personal-ai/plugins")
        assert description.json() == switched.json()
        events = (await restored["admin"].get("/api/personal-ai/admin/events")).json()
        assert events[0]["action"] == "plugins.changed"


async def test_initialize_is_repeatable_and_recreates_a_missing_switch_table(
    settings: Settings,
) -> None:
    # Given an initialized workspace whose plugin switch table is gone
    database = Database(settings)
    try:
        async with database.engine.begin() as connection:
            await connection.execute(text("DROP TABLE assistant_plugin_switches"))

        # When the schema is initialized twice
        await database.initialize()
        await database.initialize()

        # Then the baseline marker is unchanged, the workspace is kept and the table is back, empty
        async with database.sessions() as session:
            assert await session.scalar(text("SELECT max(version) FROM ontograph_schema")) == 1
            assert await session.get(WorkspaceMetaRow, WORKSPACE_ID) is not None
            assert await session.scalar(text("SELECT count(*) FROM assistant_plugin_switches")) == 0
        path = settings.data_dir / "after-initialize.json"
        await export_backup(settings, path)
        assert read_backup(path).plugin_switches == []
    finally:
        await database.close()


@pytest.mark.parametrize("invalid", ["duplicate-scope", "old-version"])
async def test_backup_rejects_ambiguous_or_legacy_switch_state(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    invalid: str,
) -> None:
    config, clients = org
    assert (await change(clients["admin"], "tool-case-timeline", False)).status_code == 200
    path = config.data_dir / "switch-validation.json"
    await export_backup(config, path)
    payload = read_backup(path).model_dump()
    payload["ai_admin_events"] = []
    if invalid == "duplicate-scope":
        payload["plugin_switches"] *= 2
    else:
        payload["version"] = 18
    with pytest.raises(MaintenanceError, match="Duplicate assistant plugin scope|format 19"):
        Backup.model_validate(payload)


async def test_restore_refuses_to_overwrite_existing_switch_controls(
    settings: Settings,
    restore_settings: Settings,
) -> None:
    from harbor.plugin_switch_contracts import PluginSwitchState

    path = settings.data_dir / "empty-switches.json"
    await export_backup(settings, path)
    database = Database(restore_settings)
    try:
        await database.initialize()
        state = PluginSwitchState(
            scope="0" * 64, revision=3, overrides={"tool-case-timeline": True}
        )
        async with database.sessions.begin() as session:
            session.add(
                PluginSwitchRow(
                    scope=state.scope, revision=3, overrides_json=state.model_dump_json()
                )
            )
        with pytest.raises(MaintenanceError, match="empty"):
            await import_backup(restore_settings, path)
        async with database.sessions() as session:
            row = await session.get(PluginSwitchRow, state.scope)
            assert row is not None and row.revision == 3
    finally:
        await database.close()
