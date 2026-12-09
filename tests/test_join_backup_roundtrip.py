from base64 import b64decode
from pathlib import Path

import pytest
from dataset_backup_fixture import restored_form
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite
from test_join_backup_fixtures import joined_history
from test_property_backup import select_value

from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_records import IngestionSession
from harbor.join_backup import archived_reference
from harbor.join_reference import resolve_pipeline_reference
from harbor.maintenance import export_backup, import_backup
from harbor.source_policy import ALLOW_ALL
from harbor.store import load_workspace

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("transformed_reference", [False, True])
@pytest.mark.parametrize("selected", [False, True])
async def test_join_archive_restores_both_sources_versions_and_display_decision(
    tmp_path: Path,
    restore_settings: Settings,
    transformed_reference: bool,
    selected: bool,
) -> None:
    assert restore_settings.database_schema.startswith("test_harbor_restore_")
    original = joined_history(transformed_reference=transformed_reference)
    if selected:
        original = original.model_copy(
            update={
                "workspaces": [select_value(original.workspaces[0], -1)],
            }
        )
    original = original.model_copy(
        update={
            "dataset_revisions": list(reversed(original.dataset_revisions)),
        }
    )
    source, destination = tmp_path / "original-join.json", tmp_path / "restored-join.json"
    rewrite(source, original)
    await import_backup(restore_settings, source)
    await export_backup(restore_settings, destination)
    restored = read_backup(destination)
    expected = restored_form(original, restored).workspaces[0]
    assert restored.version == 21
    assert restored.pipelines == original.pipelines
    assert restored.pipeline_versions == original.pipeline_versions
    assert {r.revision.id: r for r in restored.dataset_revisions} == {
        r.revision.id: r for r in original.dataset_revisions
    }
    assert restored.files == original.files
    for digest in original.files:
        assert (restore_settings.data_dir / "evidence" / digest).is_file()
    before, after = original.workspaces[0], restored.workspaces[0]
    assert expected.ontology is not None and after.ontology is not None
    assert {a.id: a for a in after.ontology.assertions} == {
        a.id: a for a in expected.ontology.assertions
    }
    assert {e.id: e for e in after.evidence} == {e.id: e for e in expected.evidence}
    assert after.proposals == before.proposals
    assert after.audit == before.audit
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            workspace = await load_workspace(session)
            runtime = await resolve_pipeline_reference(
                IngestionSession(
                    session,
                    restore_settings,
                    Identity(id="reviewer"),
                    workspace,
                    ALLOW_ALL,
                ),
                original.pipeline_versions[-1],
            )
            assert runtime == archived_reference(
                original,
                original.pipeline_versions[-1],
                before,
                {key: b64decode(value) for key, value in original.files.items()},
            )
    finally:
        await database.close()
