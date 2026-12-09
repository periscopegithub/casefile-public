from pathlib import Path

import pytest
from dataset_backup_fixture import history_backup, restored_form
from dataset_backup_links import relationship_backup
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite

from harbor.config import Settings
from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_contracts import PreviewResult
from harbor.maintenance import MaintenanceError, export_backup, import_backup

pytestmark = pytest.mark.anyio


async def test_revisions_sources_and_identities_survive_restore(
    tmp_path: Path, restore_settings: Settings
) -> None:
    # Given approved ingestion history with preserved assertions and a missing second row.
    original = history_backup()
    source = tmp_path / "original.json"
    rewrite(source, original)
    # When restoring to an isolated schema and evidence directory, then re-exporting.
    await import_backup(restore_settings, source)
    destination = restore_settings.data_dir / "roundtrip.json"
    await export_backup(restore_settings, destination)
    restored = read_backup(destination)
    expected = restored_form(original, restored)
    # Then every ingestion contract, source byte and permission is retained.
    assert restored.datasets == original.datasets
    assert restored.dataset_uploads == expected.dataset_uploads
    assert restored.dataset_mappings == original.dataset_mappings
    assert restored.dataset_revisions == original.dataset_revisions
    assert sorted(restored.dataset_identities, key=lambda i: i.source_id) == sorted(
        original.dataset_identities, key=lambda i: i.source_id
    )
    assert restored.files == original.files
    assert restored.users == original.users
    before = expected.workspaces[0].ontology
    after = restored.workspaces[0].ontology
    assert before is not None and after is not None
    assert after.object_types == before.object_types
    assert after.link_types == before.link_types
    assert {o.id: o for o in after.objects} == {o.id: o for o in before.objects}
    assert {a.id: a for a in after.assertions} == {a.id: a for a in before.assertions}
    assert after.links == before.links


async def test_cancelled_preview_and_unapproved_bytes_survive_restore(
    tmp_path: Path, restore_settings: Settings
) -> None:
    # Given an interrupted preview whose job was cancelled before any approval.
    original = history_backup()
    workspace = original.workspaces[0]
    assert workspace.ontology is not None
    empty = workspace.model_copy(
        update={
            "meta": workspace.meta.model_copy(update={"version": 1}),
            "evidence": [],
            "ontology": workspace.ontology.model_copy(
                update={"objects": [], "assertions": [], "links": []}
            ),
        }
    )
    revision = original.dataset_revisions[0].revision.model_copy(
        update={
            "status": "queued",
            "preview_digest": "",
            "counts": {},
            "changes": [],
            "errors": [],
            "reviewed_by": None,
            "reviewed_at": None,
            "decision_request_id": None,
            "applied_version": None,
        }
    )
    snapshot = original.model_copy(
        update={
            "workspaces": [empty],
            "dataset_identities": [],
            "dataset_revisions": [
                BackupDatasetRevision(revision=revision, preview=PreviewResult())
            ],
            "jobs": [
                original.jobs[0].model_copy(
                    update={"status": "cancelled", "payload_json": revision.model_dump_json()}
                )
            ],
        }
    )
    source = tmp_path / "cancelled.json"
    rewrite(source, snapshot)
    # When restored and exported without replaying the cancelled worker.
    await import_backup(restore_settings, source)
    destination = restore_settings.data_dir / "cancelled-roundtrip.json"
    await export_backup(restore_settings, destination)
    restored = read_backup(destination)
    # Then the effective terminal state and both unapproved uploads survive without evidence.
    assert restored.dataset_revisions[0].revision.status == "cancelled"
    assert restored.files == snapshot.files
    assert len(restored.dataset_uploads) == 2
    assert restored.workspaces[0].evidence == []
    assert restored.dataset_identities == []


async def test_export_refuses_overwriting_previous_snapshot(
    tmp_path: Path, restore_settings: Settings
) -> None:
    # Given a prior immutable backup file.
    source = tmp_path / "existing.json"
    rewrite(source, history_backup())
    previous = source.read_bytes()
    # When export targets it, then it refuses before connecting to storage.
    with pytest.raises(MaintenanceError, match="already exists"):
        await export_backup(restore_settings, source)
    assert source.read_bytes() == previous


async def test_directed_relationship_and_original_citation_survive_restore(
    tmp_path: Path, restore_settings: Settings
) -> None:
    # Given separately approved person, organization and relationship datasets.
    original = relationship_backup()
    source = tmp_path / "relationships.json"
    rewrite(source, original)
    # When restoring and exporting the complete ingestion archive.
    await import_backup(restore_settings, source)
    destination = restore_settings.data_dir / "relationship-roundtrip.json"
    await export_backup(restore_settings, destination)
    restored = read_backup(destination)
    expected = restored_form(original, restored)
    # Then direction, endpoint identities and exact source references remain unchanged.
    before = expected.workspaces[0].ontology
    after = restored.workspaces[0].ontology
    assert before is not None and after is not None
    assert after.links == before.links
    assert after.links[0].source is not None
    assert after.link_types[0].directional is True
    assert restored.files == original.files
