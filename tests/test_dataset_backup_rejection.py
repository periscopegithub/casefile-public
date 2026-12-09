from base64 import b64decode, b64encode
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import uuid4

import pytest
from dataset_backup_fixture import history_backup, restored_form
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite

from harbor.config import Settings
from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_backup_validation import validate_datasets
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.maintenance import Backup, MaintenanceError, export_backup, import_backup


def rejected_backup() -> Backup:
    snapshot = history_backup()
    workspace = snapshot.workspaces[0]
    assert workspace.ontology is not None
    raw = b"id,name,age\n001,Ada,invalid-age\n"
    parsed = parse_upload(raw, "csv")
    digest = sha256(raw).hexdigest()
    upload = snapshot.dataset_uploads[0].model_copy(
        update={
            "id": "upload-rejected",
            "source_sha256": digest,
            "size_bytes": len(raw),
            "row_count": len(parsed.rows),
            "fields": parsed.fields,
            "sample_rows": parsed.rows[:5],
        }
    )
    context = PreviewContext(
        snapshot.datasets[0],
        upload,
        snapshot.dataset_mappings[0],
        workspace.ontology,
        snapshot.dataset_identities,
    )
    preview = build_preview(context, parsed)
    assert preview.errors
    revision = snapshot.dataset_revisions[-1].revision.model_copy(
        update={
            "id": "revision-rejected",
            "upload_id": upload.id,
            "job_id": "revision-rejected",
            "number": 3,
            "expected_version": workspace.meta.version,
            "request_id": uuid4(),
            "status": "rejected",
            "source_sha256": digest,
            "preview_digest": preview_digest(context, preview, workspace.meta.version),
            "counts": preview.counts,
            "changes": preview.changes,
            "errors": preview.errors,
            "decision_request_id": uuid4(),
            "applied_version": None,
        }
    )
    job = snapshot.jobs[-1].model_copy(
        update={
            "id": revision.job_id,
            "payload_json": revision.model_dump_json(),
            "deduplication_key": f"dataset:{revision.id}",
        }
    )
    return snapshot.model_copy(
        update={
            "dataset_uploads": [*snapshot.dataset_uploads, upload],
            "dataset_revisions": [
                *snapshot.dataset_revisions,
                BackupDatasetRevision(revision=revision, preview=preview),
            ],
            "jobs": [*snapshot.jobs, job],
            "files": {**snapshot.files, digest: b64encode(raw).decode()},
        }
    )


def test_rejected_revision_retains_original_validation_errors() -> None:
    # Given a reviewed rejection of a genuine integer-conversion error.
    snapshot = rejected_backup()
    before = snapshot.model_dump_json()
    files = {key: b64decode(value) for key, value in snapshot.files.items()}
    # When validating the archive, then rejected errors are accepted unchanged.
    validate_datasets(snapshot, snapshot.workspaces, files)
    assert snapshot.model_dump_json() == before


@pytest.mark.parametrize("status", ["ready", "approved"])
def test_error_retaining_revision_cannot_be_ready_or_approved(
    status: Literal["ready", "approved"],
) -> None:
    # Given the identical invalid preview mislabeled ready or approved.
    snapshot = rejected_backup()
    item = snapshot.dataset_revisions[-1]
    corrupted = snapshot.model_copy(
        update={
            "dataset_revisions": [
                *snapshot.dataset_revisions[:-1],
                item.model_copy(
                    update={"revision": item.revision.model_copy(update={"status": status})}
                ),
            ]
        }
    )
    files = {key: b64decode(value) for key, value in corrupted.files.items()}
    # When / Then validation still denies the whole invalid revision.
    with pytest.raises(MaintenanceError, match="validation errors"):
        validate_datasets(corrupted, corrupted.workspaces, files)


@pytest.mark.parametrize("field", ["preview_digest", "errors", "reviewed_by"])
@pytest.mark.anyio
async def test_rejected_archive_tampering_fails_before_database_access(
    tmp_path: Path,
    field: Literal["preview_digest", "errors", "reviewed_by"],
) -> None:
    # Given a fresh envelope checksum but corrupted rejected-revision metadata.
    snapshot = rejected_backup()
    item = snapshot.dataset_revisions[-1]
    changes = {"preview_digest": "0" * 64, "errors": [], "reviewed_by": None}
    corrupted = snapshot.model_copy(
        update={
            "dataset_revisions": [
                *snapshot.dataset_revisions[:-1],
                item.model_copy(
                    update={"revision": item.revision.model_copy(update={field: changes[field]})}
                ),
            ]
        }
    )
    source = tmp_path / "tampered-rejection.json"
    rewrite(source, corrupted)
    settings = Settings(database_url="not-a-database-url", data_dir=tmp_path / "restored")
    # When / Then strict digest, summary and review checks fail before database access.
    with pytest.raises(MaintenanceError):
        await import_backup(settings, source)
    assert not settings.data_dir.exists()


@pytest.mark.anyio
async def test_rejected_errors_and_unapproved_bytes_survive_restore(
    tmp_path: Path,
    restore_settings: Settings,
) -> None:
    # Given two approved revisions followed by a rejected invalid revision.
    original = rejected_backup()
    source = tmp_path / "rejected.json"
    rewrite(source, original)
    # When restoring and re-exporting from a unique isolated schema and evidence directory.
    await import_backup(restore_settings, source)
    destination = restore_settings.data_dir / "rejected-roundtrip.json"
    await export_backup(restore_settings, destination)
    restored = read_backup(destination)
    expected = restored_form(original, restored)
    # Then all decisions, errors, digests and raw bytes survive without importing invalid rows.
    assert restored.dataset_revisions == original.dataset_revisions
    assert restored.files == original.files
    assert restored.workspaces[0].meta.version == original.workspaces[0].meta.version
    assert restored.workspaces[0].evidence == expected.workspaces[0].evidence
    before = expected.workspaces[0].ontology
    after = restored.workspaces[0].ontology
    assert before is not None and after is not None
    assert {a.id: a for a in after.assertions} == {a.id: a for a in before.assertions}
    assert {o.id: o for o in after.objects} == {o.id: o for o in before.objects}
    rejected_upload = original.dataset_uploads[-1]
    assert (
        restore_settings.data_dir / "evidence" / rejected_upload.source_sha256
    ).read_bytes() == b64decode(original.files[rejected_upload.source_sha256])
