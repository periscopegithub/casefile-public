from hashlib import sha256

import pytest
from dataset_backup_fixture import history_backup
from test_pipeline_backup_fixtures import pipeline_catalog

from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_contracts import ParsedUpload
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.maintenance import MaintenanceError
from harbor.pipeline_backup_validation import validate_pipeline_result
from harbor.pipeline_contracts import PipelineRef, TrimStep


def numeric_preview() -> tuple[PreviewContext, BackupDatasetRevision, ParsedUpload]:
    archive = history_backup()
    _, versions = pipeline_catalog()
    raw = b'[{"id":"003","name":" Cy ","age":42,"flag":1}]'
    versions[0] = versions[0].model_copy(
        update={
            "steps": [TrimStep(op="trim", field="name", output="clean_name")],
        }
    )
    parsed = parse_upload(raw, "json")
    upload = archive.dataset_uploads[0].model_copy(
        update={
            "format": "json",
            "source_sha256": sha256(raw).hexdigest(),
            "size_bytes": len(raw),
            "row_count": 1,
            "fields": parsed.fields,
            "sample_rows": parsed.rows,
        }
    )
    mapping = archive.dataset_mappings[0].model_copy(
        update={
            "display_name_field": "clean_name",
            "ignored_fields": ["flag"],
        }
    )
    ontology = archive.workspaces[0].ontology
    assert ontology is not None
    context = PreviewContext(
        archive.datasets[0], upload, mapping, ontology, [], pipeline=versions[0]
    )
    preview = build_preview(context, parsed)
    assert (
        not preview.errors and preview.pipeline_run is not None and preview.transformed is not None
    )
    revision = archive.dataset_revisions[0].revision.model_copy(
        update={
            "pipeline": PipelineRef(pipeline_id=versions[0].pipeline_id, version=1),
            "status": "ready",
            "source_sha256": upload.source_sha256,
            "preview_digest": preview_digest(context, preview, 1),
            "engine_version": "1",
            "output_sha256": preview.pipeline_run.output_sha256,
            "pipeline_run": preview.pipeline_run,
            "transformed_sample_rows": preview.transformed.rows,
        }
    )
    return context, BackupDatasetRevision(revision=revision, preview=preview), parsed


@pytest.mark.parametrize("target", ["transformed", "sample"])
def test_pipeline_verification_distinguishes_boolean_from_number(target: str) -> None:
    # Given a ready preview with numeric JSON and a tampered true-for-one replacement.
    context, item, parsed = numeric_preview()
    assert item.preview.transformed is not None
    row = item.preview.transformed.rows[0]
    altered = row.model_copy(update={"values": {**row.values, "flag": True}})
    preview = item.preview
    revision = item.revision
    if target == "transformed":
        preview = preview.model_copy(
            update={
                "transformed": item.preview.transformed.model_copy(update={"rows": [altered]}),
            }
        )
    if target == "sample":
        revision = revision.model_copy(update={"transformed_sample_rows": [altered]})
    revision = revision.model_copy(update={"preview_digest": preview_digest(context, preview, 1)})
    # When / Then verification rejects distinct JSON values despite Python's True == 1.
    with pytest.raises(MaintenanceError, match="Pipeline result"):
        validate_pipeline_result(
            context, BackupDatasetRevision(revision=revision, preview=preview), parsed
        )
