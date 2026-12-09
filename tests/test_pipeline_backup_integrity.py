from base64 import b64decode
from pathlib import Path
from typing import Literal

import pytest
from test_import_backup import rewrite
from test_pipeline_backup_fixtures import pipeline_history
from test_property_backup import select_value

from harbor.config import Settings
from harbor.dataset_backup_validation import validate_dataset_jobs, validate_datasets
from harbor.dataset_preview import PreviewContext, preview_digest
from harbor.maintenance import Backup, MaintenanceError, import_backup
from harbor.pipeline_contracts import TrimStep


def signed_preview(snapshot: Backup) -> Backup:
    item = snapshot.dataset_revisions[0]
    workspace = snapshot.workspaces[0]
    assert workspace.ontology is not None
    context = PreviewContext(
        snapshot.datasets[0],
        snapshot.dataset_uploads[0],
        snapshot.dataset_mappings[0],
        workspace.ontology,
        [],
        pipeline=snapshot.pipeline_versions[0],
    )
    revision = item.revision.model_copy(
        update={
            "preview_digest": preview_digest(context, item.preview, item.revision.expected_version),
        }
    )
    return snapshot.model_copy(
        update={
            "dataset_revisions": [
                item.model_copy(update={"revision": revision}),
                *snapshot.dataset_revisions[1:],
            ],
        }
    )


def test_pipeline_history_serialization_preserves_each_immutable_version() -> None:
    # Given approvals of two different versions of one pipeline.
    original = pipeline_history()
    # When the generated archive is serialized, parsed and independently verified.
    snapshot = Backup.model_validate_json(original.model_dump_json())
    validate_datasets(
        snapshot, snapshot.workspaces, {k: b64decode(v) for k, v in snapshot.files.items()}
    )
    validate_dataset_jobs(snapshot, snapshot.jobs)
    # Then both historical outputs and source artifacts survive exactly.
    assert snapshot == original
    assert [
        item.revision.pipeline.version
        for item in snapshot.dataset_revisions
        if item.revision.pipeline
    ] == [1, 2]
    assert snapshot.dataset_revisions[0].preview.records[0].properties == {"age": 30}
    assert snapshot.dataset_revisions[1].preview.records[0].properties == {"age": 41}
    generated = [e for e in snapshot.workspaces[0].evidence if e.file_sha256 == e.sha256]
    assert len(generated) == 3
    assert all(b64decode(snapshot.files[e.file_sha256]) == e.content.encode() for e in generated)


def test_pipeline_history_rewinds_e7_property_selections() -> None:
    # Given a reviewer selecting the transformed assertion from the second revision.
    snapshot = pipeline_history()
    workspace = select_value(snapshot.workspaces[0], -1)
    before = workspace.model_dump_json()
    # When historical pipeline replay validates the selected workspace.
    validate_datasets(snapshot, [workspace], {k: b64decode(v) for k, v in snapshot.files.items()})
    # Then verification leaves the selected property and complete history intact.
    assert workspace.model_dump_json() == before
    assert workspace.ontology is not None
    assert workspace.ontology.objects[0].properties["age"] == 41


@pytest.mark.parametrize(
    "field",
    [
        "engine_version",
        "output_sha256",
        "input_rows",
        "output_rows",
        "fields",
        "steps",
        "derivations",
        "excluded_rows",
        "transformed",
        "transformed_sample_rows",
    ],
)
def test_resigned_pipeline_result_is_recomputed_from_original_bytes(field: str) -> None:
    # Given a forged result whose revision and preview hashes have been made consistent.
    snapshot = pipeline_history()
    values = snapshot.model_dump(mode="json")
    item = values["dataset_revisions"][0]
    run = item["preview"]["pipeline_run"]
    if field == "engine_version":
        run[field] = "future"
    if field == "output_sha256":
        run[field] = "0" * 64
    if field in {"input_rows", "output_rows"}:
        run[field] += 1
    if field == "fields":
        run[field] = ["forged"]
    if field in {"steps", "derivations"}:
        run[field] = []
    if field == "excluded_rows":
        run[field] = [999]
    if field == "transformed":
        item["preview"]["transformed"]["rows"][0]["values"]["clean_age"] = "999"
    if field == "transformed_sample_rows":
        item["revision"][field] = []
    item["revision"]["pipeline_run"] = run
    item["revision"]["output_sha256"] = run["output_sha256"]
    snapshot = signed_preview(Backup.model_validate(values))
    # When / Then verification rejects the forged run despite its freshly signed digest.
    with pytest.raises(MaintenanceError, match="Pipeline result"):
        validate_datasets(
            snapshot, snapshot.workspaces, {k: b64decode(v) for k, v in snapshot.files.items()}
        )


@pytest.mark.parametrize("corruption", ["missing", "recipe", "engine"])
def test_old_pipeline_version_tampering_is_rejected(corruption: str) -> None:
    # Given a used version one and a distinct version two retained alongside it.
    snapshot = pipeline_history()
    first, second = snapshot.pipeline_versions
    versions = [first, second]
    if corruption == "missing":
        versions = [second]
    if corruption == "recipe":
        versions[0] = first.model_copy(
            update={
                "steps": [TrimStep(op="trim", field="name", output="clean_age")],
            }
        )
    if corruption == "engine":
        versions[0] = first.model_copy(update={"engine_version": "2"})
    snapshot = snapshot.model_copy(update={"pipeline_versions": versions})
    # When / Then selecting the latest version cannot conceal corruption of the old one.
    with pytest.raises(MaintenanceError):
        validate_datasets(
            snapshot, snapshot.workspaces, {k: b64decode(v) for k, v in snapshot.files.items()}
        )


@pytest.mark.parametrize("corruption", ["artifact", "job"])
@pytest.mark.anyio
async def test_pipeline_tampering_fails_before_database_access(
    tmp_path: Path,
    corruption: Literal["artifact", "job"],
) -> None:
    # Given a valid outer envelope with altered lineage or an initial job binding.
    snapshot = pipeline_history()
    values = snapshot.model_dump(mode="json")
    if corruption == "artifact":
        generated = next(
            e for e in values["workspaces"][0]["evidence"] if e["file_sha256"] == e["sha256"]
        )
        generated["locator"] = "forged"
    if corruption == "job":
        values["jobs"][0]["payload_json"] = snapshot.dataset_revisions[1].revision.model_dump_json()
    source = tmp_path / "pipeline-tampered.json"
    rewrite(source, Backup.model_validate(values))
    settings = Settings(database_url="not-a-database-url", data_dir=tmp_path / "restored")
    # When / Then the real restore boundary rejects it without database or evidence writes.
    with pytest.raises(MaintenanceError):
        await import_backup(settings, source)
    assert not settings.data_dir.exists()
