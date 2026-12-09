import json
import re
from base64 import b64decode
from hashlib import sha256
from pathlib import Path

import pytest
from dataset_backup_fixture import history_backup
from test_import_backup import rewrite

from harbor import maintenance
from harbor.config import Settings
from harbor.dataset_backup_validation import validate_datasets
from harbor.maintenance import Backup, MaintenanceError, import_backup
from harbor.maintenance_contracts import NOT_ONTOGRAPH

CORRUPTIONS = {
    "workspace": "Dataset references a missing workspace or ontology",
    "upload": "Revision references a missing dataset, upload or mapping",
    "mapping": "Revision references a missing dataset, upload or mapping",
    "digest": "Revision preview digest mismatch",
    "identity": "Dataset identity references a missing or incorrectly typed record",
    "assertion": "Approved dataset assertion is missing or altered",
    "source": "Original source missing from backup",
}


class ReachedDatabase(Exception):
    pass


def reached(_: Settings) -> None:
    raise ReachedDatabase


def exactly(message: str) -> str:
    return f"^{re.escape(message)}$"


def test_new_backup_payload_starts_at_inner_version_21() -> None:
    # Given the minimum valid backup payload.
    values = dict(workspaces=[], jobs=[], files={}, model_usage={})
    # When a new snapshot is created.
    snapshot = Backup.model_validate(values)
    # Then it uses the ingestion-aware format.
    assert snapshot.version == 21


@pytest.mark.parametrize("version", range(2, 7))
def test_legacy_backups_have_empty_dataset_archive(version: int) -> None:
    # Given a previous-format inner payload without ingestion fields.
    values = dict(version=version, workspaces=[], jobs=[], files={}, model_usage={})
    # When parsed by the current format contract.
    snapshot = Backup.model_validate(values)
    # Then absent ingestion history remains empty.
    assert snapshot.datasets == snapshot.dataset_uploads == snapshot.dataset_revisions == []


@pytest.mark.parametrize("version", range(2, 7))
@pytest.mark.anyio
async def test_casefile_archives_are_refused_before_their_payload_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: int
) -> None:
    # Given an older Casefile archive without ingestion fields, so without an Ontograph envelope.
    payload = json.dumps(
        dict(version=version, workspaces=[], memberships=[], jobs=[], files={}, model_usage={})
    )
    source = tmp_path / "casefile.json"
    digest = sha256(payload.encode()).hexdigest()
    source.write_text(json.dumps({"payload": payload, "sha256": digest}))
    monkeypatch.setattr(maintenance, "Database", reached)
    settings = Settings(database_url="not-a-database-url", data_dir=tmp_path / "restored")
    # When restore runs, then the envelope is refused before any payload or database work.
    with pytest.raises(MaintenanceError, match=exactly(NOT_ONTOGRAPH)):
        await import_backup(settings, source)
    assert not settings.data_dir.exists()


def test_history_validation_accepts_retained_values_and_missing_rows() -> None:
    # Given two approved revisions, including a missing row and changed property.
    snapshot = history_backup()
    # When source and revision provenance is checked.
    validate_datasets(
        snapshot, snapshot.workspaces, {k: b64decode(v) for k, v in snapshot.files.items()}
    )
    # Then first catalog values and all three source assertions remain available.
    ontology = snapshot.workspaces[0].ontology
    assert ontology is not None
    assert [o.properties["age"] for o in ontology.objects] == [30, 40]
    assert [a.value for a in ontology.assertions] == [30, 40, 31]


@pytest.mark.anyio
async def test_an_intact_history_archive_passes_every_check_before_the_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given the intact ingestion history written through the shared envelope helper.
    source = tmp_path / "intact.json"
    rewrite(source, history_backup())
    monkeypatch.setattr(maintenance, "Database", reached)
    settings = Settings(database_url="not-a-database-url", data_dir=tmp_path / "restored")
    # When restore runs, then the envelope, checksums and provenance all pass first.
    with pytest.raises(ReachedDatabase):
        await import_backup(settings, source)
    assert not settings.data_dir.exists()


@pytest.mark.parametrize("corruption", list(CORRUPTIONS))
@pytest.mark.anyio
async def test_corrupt_history_fails_before_database_creation(
    tmp_path: Path, corruption: str
) -> None:
    # Given a valid outer envelope with tampered ingestion history.
    snapshot = history_backup()
    first = snapshot.dataset_revisions[0]
    if corruption == "workspace":
        snapshot = snapshot.model_copy(update={"workspaces": []})
    if corruption == "upload":
        snapshot = snapshot.model_copy(update={"dataset_uploads": []})
    if corruption == "mapping":
        snapshot = snapshot.model_copy(update={"dataset_mappings": []})
    if corruption == "digest":
        snapshot = snapshot.model_copy(
            update={
                "dataset_revisions": [
                    first.model_copy(
                        update={
                            "revision": first.revision.model_copy(
                                update={"preview_digest": "0" * 64}
                            )
                        }
                    ),
                    *snapshot.dataset_revisions[1:],
                ]
            }
        )
    if corruption == "identity":
        snapshot = snapshot.model_copy(
            update={
                "dataset_identities": [
                    snapshot.dataset_identities[0].model_copy(update={"record_id": "missing"}),
                    *snapshot.dataset_identities[1:],
                ]
            }
        )
    if corruption == "assertion":
        workspace = snapshot.workspaces[0]
        assert workspace.ontology is not None
        snapshot = snapshot.model_copy(
            update={
                "workspaces": [
                    workspace.model_copy(
                        update={
                            "ontology": workspace.ontology.model_copy(update={"assertions": []})
                        }
                    )
                ]
            }
        )
    if corruption == "source":
        snapshot = snapshot.model_copy(update={"files": {}})
    source = tmp_path / "corrupt.json"
    rewrite(source, snapshot)
    settings = Settings(database_url="not-a-database-url", data_dir=tmp_path / "restored")
    # When restore runs, then provenance rejection happens before opening any database.
    with pytest.raises(MaintenanceError, match=exactly(CORRUPTIONS[corruption])):
        await import_backup(settings, source)
    assert not settings.data_dir.exists()
