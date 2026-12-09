from base64 import b64decode, b64encode
from hashlib import sha256
from uuid import uuid4

from dataset_backup_fixture import history_backup
from test_pipeline_backup_fixtures import pipeline_history

from harbor.dataset_apply import apply_preview
from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_contracts import Dataset, DatasetRevision, DatasetUpload, MappingVersion
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.join_backup import archived_reference
from harbor.join_contracts import JoinReference, JoinStep
from harbor.maintenance import Backup, BackupJob
from harbor.pipeline_contracts import Pipeline, PipelineRef, PipelineVersion


def joined_history(*, transformed_reference: bool = False) -> Backup:
    original = pipeline_history() if transformed_reference else history_backup()
    workspace = original.workspaces[0]
    timestamp = "2026-09-25T00:00:00+00:00"
    dataset = Dataset(
        id="joined-people",
        name="Joined people",
        kind="object",
        type_id="person",
        request_id=uuid4(),
        created_by="reviewer",
        created_at=timestamp,
    )
    mapping = MappingVersion(
        dataset_id=dataset.id,
        version=1,
        source_id_field="id",
        display_name_field="name",
        properties={"reference_age": "age"},
        ignored_fields=[],
        request_id=uuid4(),
        created_by="reviewer",
        created_at=timestamp,
    )
    pipeline = Pipeline(
        id="join-ages",
        name="Join age",
        request_id=uuid4(),
        created_by="reviewer",
        created_at=timestamp,
    )
    version = PipelineVersion(
        pipeline_id=pipeline.id,
        version=1,
        engine_version="2",
        steps=[
            JoinStep(
                op="join",
                field="ref",
                outputs={"age": "reference_age"},
                reference=JoinReference(dataset_id="people", revision_id="revision-2"),
            )
        ],
        request_id=uuid4(),
        created_by="reviewer",
        created_at=timestamp,
    )
    payload = b"id,name,ref\n101,One,001\n102,Two,002\n103,Three, 001 \n"
    parsed = parse_upload(payload, "csv")
    digest = sha256(payload).hexdigest()
    upload = DatasetUpload(
        id="joined-upload",
        dataset_id=dataset.id,
        filename="joined.csv",
        format="csv",
        source_sha256=digest,
        size_bytes=len(payload),
        row_count=len(parsed.rows),
        fields=parsed.fields,
        sample_rows=parsed.rows[:5],
        created_by="reviewer",
        created_at=timestamp,
    )
    reference = archived_reference(
        original,
        version,
        workspace,
        {key: b64decode(value) for key, value in original.files.items()},
    )
    assert reference is not None and workspace.ontology is not None
    context = PreviewContext(
        dataset,
        upload,
        mapping,
        workspace.ontology,
        original.dataset_identities,
        pipeline=version,
        reference=reference,
    )
    preview = build_preview(context, parsed)
    assert (
        not preview.errors and preview.pipeline_run is not None and preview.transformed is not None
    )
    revision = DatasetRevision(
        id="joined-revision",
        dataset_id=dataset.id,
        upload_id=upload.id,
        mapping_version=1,
        expected_version=workspace.meta.version,
        request_id=uuid4(),
        job_id="joined-job",
        number=1,
        status="approved",
        source_sha256=digest,
        preview_digest=preview_digest(context, preview, workspace.meta.version),
        counts=preview.counts,
        changes=preview.changes,
        errors=preview.errors,
        created_by="reviewer",
        created_at=timestamp,
        reviewed_by="reviewer",
        reviewed_at=timestamp,
        decision_request_id=uuid4(),
        applied_version=workspace.meta.version + 1,
        pipeline=PipelineRef(pipeline_id=pipeline.id, version=1),
        engine_version="2",
        output_sha256=preview.pipeline_run.output_sha256,
        pipeline_run=preview.pipeline_run,
        transformed_sample_rows=preview.transformed.rows[:5],
        reference_manifest=reference.manifest,
    )
    workspace, identities = apply_preview(workspace, context, revision, parsed, preview)
    initial = revision.model_copy(
        update={
            "status": "queued",
            "preview_digest": "",
            "counts": {},
            "changes": [],
            "errors": [],
            "pipeline_run": None,
            "output_sha256": None,
            "engine_version": None,
            "transformed_sample_rows": [],
            "reviewed_by": None,
            "reviewed_at": None,
            "decision_request_id": None,
            "applied_version": None,
        }
    )
    job = BackupJob(
        id=revision.job_id,
        user_id="reviewer",
        kind="dataset_preview",
        status="completed",
        payload_json=initial.model_dump_json(),
        created_at=timestamp,
        attempts=1,
        error=None,
        deduplication_key="dataset:joined-revision",
    )
    files = {**original.files, digest: b64encode(payload).decode()}
    for evidence in workspace.evidence:
        if evidence.file_sha256 == evidence.sha256:
            files[evidence.file_sha256] = b64encode(evidence.content.encode()).decode()
    return original.model_copy(
        update={
            "version": 10,
            "datasets": [*original.datasets, dataset],
            "dataset_uploads": [*original.dataset_uploads, upload],
            "dataset_mappings": [*original.dataset_mappings, mapping],
            "dataset_revisions": [
                *original.dataset_revisions,
                BackupDatasetRevision(revision=revision, preview=preview),
            ],
            "dataset_identities": [*original.dataset_identities, *identities],
            "pipelines": [*original.pipelines, pipeline],
            "pipeline_versions": [*original.pipeline_versions, version],
            "workspaces": [workspace],
            "files": files,
            "jobs": [*original.jobs, job],
        }
    )
