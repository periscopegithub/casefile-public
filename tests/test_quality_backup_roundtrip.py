from pathlib import Path

import pytest
from dataset_backup_fixture import restored_form
from sqlalchemy import text
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite
from test_quality_backup_fixtures import quality_history

from harbor.config import Settings
from harbor.database import Database
from harbor.maintenance import export_backup, import_backup
from harbor.quality_backup import export_quality

pytestmark = pytest.mark.anyio


async def test_quality_backup_restores_history_and_embedded_reports(
    tmp_path: Path, restore_settings: Settings
) -> None:
    assert restore_settings.database_schema.startswith("test_harbor_restore_")
    original = quality_history()
    source, destination = tmp_path / "quality-original.json", tmp_path / "quality-restored.json"
    rewrite(source, original)
    await import_backup(restore_settings, source)
    await export_backup(restore_settings, destination)
    restored = read_backup(destination)
    assert restored.version == 21
    assert restored.quality_policies == original.quality_policies
    assert restored.quality_policy_states == original.quality_policy_states
    assert set(a.model_dump_json() for a in restored.quality_policy_activations) == set(
        a.model_dump_json() for a in original.quality_policy_activations
    )
    assert restored.dataset_revisions == original.dataset_revisions
    assert restored.files == original.files
    expected = restored_form(original, restored)
    before, after = expected.workspaces[0].ontology, restored.workspaces[0].ontology
    assert before is not None and after is not None
    assert {a.id: a for a in after.assertions} == {a.id: a for a in before.assertions}
    assert {o.id: o for o in after.objects} == {o.id: o for o in before.objects}
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            assert list(await session.scalars(text("SELECT version FROM ontograph_schema"))) == [1]
    finally:
        await database.close()


async def test_export_before_any_quality_policy_has_empty_quality_sections(
    settings: Settings,
) -> None:
    # Given a fresh test schema with no quality policies, pointers or activations.
    database = Database(settings)
    try:
        async with database.sessions() as session:
            # When the quality sections are exported.
            archived = await export_quality(session)
            # Then the export succeeds with empty quality sections.
            assert archived.quality_policies == archived.quality_policy_states == []
            assert archived.quality_policy_activations == []
    finally:
        await database.close()


async def test_additive_registration_is_repeatable_without_changing_the_workspace(
    settings: Settings,
) -> None:
    assert settings.database_schema.startswith("test_ontograph_")
    workspace = text(
        "SELECT id, title, description, synthetic, version, workspace_json FROM workspace_meta"
    )
    database = Database(settings)
    try:
        async with database.sessions() as session:
            before = (await session.execute(workspace)).all()
        assert len(before) == 1
        await database.initialize()
        await database.initialize()
        async with database.sessions() as session:
            assert (await session.execute(workspace)).all() == before
    finally:
        await database.close()
