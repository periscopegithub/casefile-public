from pathlib import Path

import pytest
from dataset_backup_fixture import restored_form
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite
from test_pipeline_backup_fixtures import pipeline_history
from test_property_backup import select_value

from harbor.config import Settings
from harbor.maintenance import export_backup, import_backup

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("selected", [False, True])
async def test_pipeline_versions_runs_artifacts_survive_database_roundtrip(
    tmp_path: Path,
    restore_settings: Settings,
    selected: bool,
) -> None:
    # Given pipeline history and optionally a later E7 property selection in a test fixture.
    assert restore_settings.database_schema.startswith("test_harbor_restore_")
    original = pipeline_history()
    if selected:
        original = original.model_copy(
            update={
                "workspaces": [select_value(original.workspaces[0], -1)],
            }
        )
    source = tmp_path / "pipeline-original.json"
    rewrite(source, original)
    # When restoring into an isolated empty schema and exporting to a temporary path.
    await import_backup(restore_settings, source)
    destination = tmp_path / "pipeline-roundtrip.json"
    await export_backup(restore_settings, destination)
    restored = read_backup(destination)
    expected = restored_form(original, restored).workspaces[0]
    # Then immutable versions, runs, artifact bytes and reviewer choices are retained.
    assert restored.version == 21
    assert restored.pipelines == original.pipelines
    assert restored.pipeline_versions == original.pipeline_versions
    assert restored.dataset_revisions == original.dataset_revisions
    assert restored.files == original.files
    assert {job.id: job.payload_json for job in restored.jobs} == {
        job.id: job.payload_json for job in original.jobs
    }
    before, after = original.workspaces[0], restored.workspaces[0]
    assert after.proposals == before.proposals
    assert after.audit == before.audit
    assert after.evidence == expected.evidence
    assert expected.ontology is not None and after.ontology is not None
    assert {a.id: a for a in after.ontology.assertions} == {
        a.id: a for a in expected.ontology.assertions
    }
    assert {o.id: o for o in after.ontology.objects} == {o.id: o for o in expected.ontology.objects}


async def test_export_before_any_pipeline_has_empty_pipeline_sections(settings: Settings) -> None:
    # Given a fresh schema where no pipeline was ever saved.
    assert settings.database_schema.startswith("test_ontograph_")
    destination = settings.data_dir / "before-pipelines.json"
    # When it is exported.
    await export_backup(settings, destination)
    # Then the pipeline sections are empty and the payload keeps inner version 21.
    snapshot = read_backup(destination)
    assert snapshot.version == 21
    assert snapshot.pipelines == snapshot.pipeline_versions == []
