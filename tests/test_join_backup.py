from base64 import b64decode

import pytest
from test_join_backup_fixtures import joined_history
from test_pipeline_backup_fixtures import pipeline_history

from harbor.dataset_backup_validation import validate_dataset_jobs, validate_datasets
from harbor.import_backup import MaintenanceError
from harbor.maintenance import Backup


@pytest.mark.parametrize("transformed", [False, True])
def test_join_replay_is_independent_of_archive_order(transformed: bool) -> None:
    original = joined_history(transformed_reference=transformed)
    archive = original.model_copy(
        update={"dataset_revisions": list(reversed(original.dataset_revisions))}
    )
    validate_datasets(
        archive, archive.workspaces, {key: b64decode(value) for key, value in archive.files.items()}
    )
    validate_dataset_jobs(archive, archive.jobs)
    joined = archive.dataset_revisions[0].preview
    assert joined.pipeline_run is not None and joined.pipeline_run.join is not None
    assert joined.pipeline_run.join.matched_rows == [1]
    assert len(joined.records) == 3
    assert joined.records[1].properties == joined.records[2].properties == {}


@pytest.mark.parametrize("version", range(2, 10))
def test_older_formats_reject_join_content(version: int) -> None:
    archive = joined_history().model_copy(update={"version": version})
    with pytest.raises(MaintenanceError, match="format 10"):
        Backup.model_validate_json(archive.model_dump_json())


def test_format_nine_retains_engine_one_digest() -> None:
    archive = pipeline_history().model_copy(update={"version": 9})
    restored = Backup.model_validate_json(archive.model_dump_json())
    validate_datasets(
        restored,
        restored.workspaces,
        {key: b64decode(value) for key, value in restored.files.items()},
    )
    assert restored.version == 9
    assert [r.revision.preview_digest for r in restored.dataset_revisions] == [
        r.revision.preview_digest for r in archive.dataset_revisions
    ]


@pytest.mark.parametrize(
    "corruption",
    [
        "manifest",
        "reference",
        "result",
        "lineage",
        "future",
        "assertion",
        "source",
        "reference_missing",
        "reference_unapproved",
        "reference_unknown_dataset",
    ],
)
def test_join_restore_rejects_tampered_history(corruption: str) -> None:
    archive = joined_history()
    values = archive.model_dump(mode="json")
    joined = values["dataset_revisions"][-1]
    if corruption == "manifest":
        joined["revision"]["reference_manifest"]["snapshot_sha256"] = "0" * 64
    if corruption == "reference":
        values["dataset_revisions"][1]["preview"]["records"][0]["properties"]["age"] = 99
    if corruption == "result":
        joined["preview"]["transformed"]["rows"][0]["values"]["reference_age"] = 99
    if corruption == "lineage":
        joined["preview"]["pipeline_run"]["join"]["matches"][0]["reference_locator"] = "invented"
    if corruption == "future":
        values["dataset_revisions"][1]["revision"]["applied_version"] = 999
    if corruption == "assertion":
        values["workspaces"][0]["ontology"]["assertions"][-1]["metadata"]["transformation"]["join"][
            "reference_source_id"
        ] = "002"
    if corruption == "source":
        reference_source = next(
            e
            for e in values["workspaces"][0]["evidence"]
            if e["title"].startswith("Reference source row")
        )
        reference_source["locator"] = "invented source locator"
    if corruption == "reference_missing":
        values["dataset_revisions"].pop(1)
    if corruption == "reference_unapproved":
        values["dataset_revisions"][1]["revision"]["status"] = "ready"
    if corruption == "reference_unknown_dataset":
        values["pipeline_versions"][-1]["steps"][0]["reference"]["dataset_id"] = "elsewhere"
    changed = Backup.model_validate(values)
    with pytest.raises(MaintenanceError):
        validate_datasets(
            changed,
            changed.workspaces,
            {key: b64decode(value) for key, value in changed.files.items()},
        )


def test_job_reference_manifest_must_match_saved_revision() -> None:
    original = joined_history()
    job = original.jobs[-1]
    from harbor.dataset_contracts import DatasetRevision

    initial = DatasetRevision.model_validate_json(job.payload_json).model_copy(
        update={"reference_manifest": None}
    )
    jobs = [*original.jobs[:-1], job.model_copy(update={"payload_json": initial.model_dump_json()})]
    with pytest.raises(MaintenanceError, match="job inputs"):
        validate_dataset_jobs(original, jobs)
