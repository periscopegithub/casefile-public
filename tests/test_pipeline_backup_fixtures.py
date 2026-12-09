from base64 import b64decode, b64encode
from uuid import uuid4

from dataset_backup_fixture import history_backup

from harbor.dataset_apply import apply_preview
from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_contracts import DatasetIdentity
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.maintenance import Backup
from harbor.pipeline_contracts import LookupStep, Pipeline, PipelineRef, PipelineVersion, TrimStep


def pipeline_catalog() -> tuple[Pipeline, list[PipelineVersion]]:
    pipeline = Pipeline(
        id="clean-ages",
        name="Clean ages",
        request_id=uuid4(),
        created_by="reviewer",
        created_at="2026-09-22T00:00:00+00:00",
    )
    first = PipelineVersion(
        pipeline_id=pipeline.id,
        version=1,
        steps=[TrimStep(op="trim", field="age", output="clean_age")],
        request_id=uuid4(),
        created_by=pipeline.created_by,
        created_at=pipeline.created_at,
    )
    second = first.model_copy(
        update={
            "version": 2,
            "request_id": uuid4(),
            "steps": [
                LookupStep(op="lookup", field="age", output="clean_age", values={"31": "41"})
            ],
        }
    )
    return pipeline, [first, second]


def pipeline_history() -> Backup:
    original = history_backup()
    pipeline, versions = pipeline_catalog()
    mapping = original.dataset_mappings[0].model_copy(update={"properties": {"clean_age": "age"}})
    workspace = original.workspaces[0]
    assert workspace.ontology is not None
    workspace = workspace.model_copy(
        update={
            "meta": workspace.meta.model_copy(update={"version": 1}),
            "evidence": [],
            "ontology": workspace.ontology.model_copy(update={"objects": [], "assertions": []}),
        }
    )
    identities: list[DatasetIdentity] = []
    revisions: list[BackupDatasetRevision] = []
    jobs = []
    files = dict(original.files)
    for item, upload, version, job in zip(
        original.dataset_revisions, original.dataset_uploads, versions, original.jobs, strict=True
    ):
        assert workspace.ontology is not None
        context = PreviewContext(
            original.datasets[0], upload, mapping, workspace.ontology, identities, pipeline=version
        )
        parsed = parse_upload(b64decode(files[upload.source_sha256]), upload.format)
        preview = build_preview(context, parsed)
        assert not preview.errors
        assert preview.pipeline_run is not None and preview.transformed is not None
        revision = item.revision.model_copy(
            update={
                "pipeline": PipelineRef(pipeline_id=pipeline.id, version=version.version),
                "preview_digest": preview_digest(context, preview, item.revision.expected_version),
                "counts": preview.counts,
                "changes": preview.changes,
                "errors": preview.errors,
                "engine_version": version.engine_version,
                "output_sha256": preview.pipeline_run.output_sha256,
                "pipeline_run": preview.pipeline_run,
                "transformed_sample_rows": preview.transformed.rows[:5],
            }
        )
        workspace, changed = apply_preview(workspace, context, revision, parsed, preview)
        identities = [
            identity
            for identity in identities
            if identity.source_id not in {value.source_id for value in changed}
        ] + changed
        revisions.append(BackupDatasetRevision(revision=revision, preview=preview))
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
        jobs.append(job.model_copy(update={"payload_json": initial.model_dump_json()}))
    for evidence in workspace.evidence:
        if evidence.file_sha256 == evidence.sha256:
            files[evidence.file_sha256] = b64encode(evidence.content.encode()).decode()
    return original.model_copy(
        update={
            "pipelines": [pipeline],
            "pipeline_versions": versions,
            "dataset_mappings": [mapping],
            "dataset_revisions": revisions,
            "dataset_identities": identities,
            "workspaces": [workspace],
            "files": files,
            "jobs": jobs,
        }
    )
