from base64 import b64decode

from test_join_backup_fixtures import joined_history
from test_quality_backup_fixtures import quality_history

from harbor.dataset_apply import apply_preview
from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_backup_validation import validate_datasets
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.join_backup import archived_reference


def test_join_reference_replays_its_own_policy_report() -> None:
    original = joined_history()
    reference_archive = quality_history()
    workspace = reference_archive.workspaces[0]
    assert workspace.ontology is not None
    files = {**reference_archive.files, **original.files}
    raw = {digest: b64decode(value) for digest, value in files.items()}
    reference = archived_reference(reference_archive, original.pipeline_versions[0], workspace, raw)
    assert reference is not None
    context = PreviewContext(
        original.datasets[-1],
        original.dataset_uploads[-1],
        original.dataset_mappings[-1],
        workspace.ontology,
        reference_archive.dataset_identities,
        pipeline=original.pipeline_versions[0],
        reference=reference,
    )
    parsed = parse_upload(raw[context.upload.source_sha256], "csv")
    preview = build_preview(context, parsed)
    revision = original.dataset_revisions[-1].revision.model_copy(
        update={
            "expected_version": workspace.meta.version,
            "applied_version": workspace.meta.version + 1,
            "counts": preview.counts,
            "changes": preview.changes,
            "errors": preview.errors,
            "preview_digest": preview_digest(context, preview, workspace.meta.version),
            "pipeline_run": preview.pipeline_run,
        }
    )
    workspace, identities = apply_preview(workspace, context, revision, parsed, preview)
    snapshot = reference_archive.model_copy(
        update={
            "datasets": [*reference_archive.datasets, original.datasets[-1]],
            "dataset_uploads": [*reference_archive.dataset_uploads, original.dataset_uploads[-1]],
            "dataset_mappings": [
                *reference_archive.dataset_mappings,
                original.dataset_mappings[-1],
            ],
            "pipelines": original.pipelines,
            "pipeline_versions": original.pipeline_versions,
            "workspaces": [workspace],
            "files": files,
            "dataset_identities": [*reference_archive.dataset_identities, *identities],
            "dataset_revisions": [
                *reference_archive.dataset_revisions,
                BackupDatasetRevision(revision=revision, preview=preview),
            ],
        }
    )
    validate_datasets(snapshot, snapshot.workspaces, raw)
