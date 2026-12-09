import re
from pathlib import Path

import pytest
from dataset_backup_fixture import history_backup
from test_import_backup import rewrite

from harbor.config import Settings
from harbor.maintenance import MaintenanceError, import_backup

OUT_OF_SCOPE_JOB = "Revision references a missing or out-of-scope preview job"
CORRUPTIONS = {
    "duplicate_dataset": "Duplicate dataset archive identifier",
    "job_missing": OUT_OF_SCOPE_JOB,
    "job_scope": OUT_OF_SCOPE_JOB,
    "mapping_scope": "Mapping references a missing dataset or invalid version",
    "decision": "Reviewed revision lacks its decision metadata",
    "extra_assertion": "Dataset assertion has no matching approved revision",
    "stale_identity": "Dataset identities do not reflect the latest approved history",
}


@pytest.mark.parametrize("corruption", list(CORRUPTIONS))
@pytest.mark.anyio
async def test_tampered_archive_references_fail_before_database_access(
    tmp_path: Path, corruption: str
) -> None:
    # Given an internally inconsistent archive with a freshly calculated outer checksum.
    snapshot = history_backup()
    if corruption == "duplicate_dataset":
        snapshot = snapshot.model_copy(
            update={"datasets": [*snapshot.datasets, snapshot.datasets[0]]}
        )
    if corruption == "job_missing":
        snapshot = snapshot.model_copy(update={"jobs": []})
    if corruption == "job_scope":
        snapshot = snapshot.model_copy(
            update={
                "jobs": [
                    snapshot.jobs[0].model_copy(update={"kind": "investigate"}),
                    *snapshot.jobs[1:],
                ]
            }
        )
    if corruption == "mapping_scope":
        snapshot = snapshot.model_copy(
            update={
                "dataset_mappings": [
                    snapshot.dataset_mappings[0].model_copy(update={"dataset_id": "foreign"})
                ]
            }
        )
    if corruption == "decision":
        first = snapshot.dataset_revisions[0]
        snapshot = snapshot.model_copy(
            update={
                "dataset_revisions": [
                    first.model_copy(
                        update={"revision": first.revision.model_copy(update={"reviewed_by": None})}
                    ),
                    *snapshot.dataset_revisions[1:],
                ]
            }
        )
    if corruption == "stale_identity":
        first = snapshot.dataset_revisions[0]
        latest = next(i for i in snapshot.dataset_identities if i.source_id == "001")
        stale = latest.model_copy(
            update={"revision_id": first.revision.id, "record": first.preview.records[0]}
        )
        snapshot = snapshot.model_copy(
            update={
                "dataset_identities": [
                    stale,
                    *[i for i in snapshot.dataset_identities if i.source_id != "001"],
                ]
            }
        )
    if corruption == "extra_assertion":
        workspace = snapshot.workspaces[0]
        assert workspace.ontology is not None
        forged = workspace.ontology.assertions[0].model_copy(update={"id": "unapproved-assertion"})
        snapshot = snapshot.model_copy(
            update={
                "workspaces": [
                    workspace.model_copy(
                        update={
                            "ontology": workspace.ontology.model_copy(
                                update={"assertions": [*workspace.ontology.assertions, forged]}
                            )
                        }
                    )
                ]
            }
        )
    source = tmp_path / "tampered.json"
    rewrite(source, snapshot)
    settings = Settings(database_url="not-a-database-url", data_dir=tmp_path / "restored")
    # When restoring, then reference validation rejects it before database or evidence writes.
    with pytest.raises(MaintenanceError, match=f"^{re.escape(CORRUPTIONS[corruption])}$"):
        await import_backup(settings, source)
    assert not settings.data_dir.exists()
