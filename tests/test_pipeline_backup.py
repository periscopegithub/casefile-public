import re
from typing import Final

import pytest
from dataset_backup_fixture import history_backup
from test_pipeline_backup_fixtures import pipeline_catalog

from harbor.dataset_backup_validation import validate_dataset_jobs
from harbor.dataset_contracts import DatasetRevision
from harbor.maintenance import Backup, MaintenanceError
from harbor.pipeline_backup_validation import validate_pipeline_catalog
from harbor.pipeline_contracts import PipelineRef

DUPLICATE: Final = "Duplicate pipeline archive identifier or request"
CORRUPTIONS: Final = {
    "workspace": "Pipeline references a missing workspace",
    "parent": "Pipeline version references a missing pipeline or invalid version",
    "pipeline_id": DUPLICATE,
    "pipeline_request": DUPLICATE,
    "version": DUPLICATE,
    "request": DUPLICATE,
    "engine": "Unsupported archived pipeline engine version",
}


def test_new_backup_uses_format_ten() -> None:
    # Given an empty, synthetic archive.
    values = dict(workspaces=[], jobs=[], files={}, model_usage={})
    # When generating a backup with the current contract.
    snapshot = Backup.model_validate(values)
    # Then join-capable format ten is emitted.
    assert snapshot.version == 21


@pytest.mark.parametrize("version", range(2, 9))
def test_legacy_backup_without_pipeline_content_remains_readable(version: int) -> None:
    # Given any supported legacy format with no pipeline fields.
    values = dict(version=version, workspaces=[], jobs=[], files={}, model_usage={})
    # When parsing and serializing it without a migration.
    snapshot = Backup.model_validate_json(Backup.model_validate(values).model_dump_json())
    # Then its original format is preserved.
    assert snapshot.version == version
    assert snapshot.pipelines == snapshot.pipeline_versions == []


@pytest.mark.parametrize("version", range(2, 9))
@pytest.mark.parametrize("content", ["catalog", "version", "revision", "job", "result"])
def test_legacy_format_rejects_pipeline_content(version: int, content: str) -> None:
    # Given a legacy archive carrying newly introduced pipeline content.
    snapshot = history_backup().model_copy(update={"version": version})
    pipeline, versions = pipeline_catalog()
    values = snapshot.model_dump(mode="json")
    if content == "catalog":
        values["pipelines"] = [pipeline.model_dump(mode="json")]
    if content == "version":
        values["pipeline_versions"] = [versions[0].model_dump(mode="json")]
    if content == "revision":
        values["dataset_revisions"][0]["revision"]["pipeline"] = {
            "pipeline_id": pipeline.id,
            "version": 1,
        }
    if content == "job":
        initial = DatasetRevision.model_validate_json(snapshot.jobs[0].payload_json)
        initial = initial.model_copy(
            update={
                "pipeline": PipelineRef(pipeline_id=pipeline.id, version=1),
            }
        )
        values["jobs"][0]["payload_json"] = initial.model_dump_json()
    if content == "result":
        values["dataset_revisions"][0]["preview"]["transformed"] = {"fields": [], "rows": []}
    # When / Then parsing rejects the content before any restore can begin.
    with pytest.raises(MaintenanceError, match="format 9"):
        Backup.model_validate(values)


@pytest.mark.parametrize("corruption", list(CORRUPTIONS))
def test_pipeline_catalog_rejects_invalid_scope_or_uniqueness(corruption: str) -> None:
    # Given a complete catalog and one broken identity, scope, or engine binding.
    snapshot = history_backup()
    pipeline, versions = pipeline_catalog()
    pipelines = [pipeline]
    workspaces = [] if corruption == "workspace" else snapshot.workspaces
    if corruption == "parent":
        versions[0] = versions[0].model_copy(update={"pipeline_id": "missing"})
    if corruption == "pipeline_id":
        pipelines.append(pipeline)
    if corruption == "pipeline_request":
        pipelines.append(pipeline.model_copy(update={"id": "second"}))
    if corruption == "version":
        versions.append(versions[0])
    if corruption == "request":
        versions.append(versions[0].model_copy(update={"version": 3}))
    if corruption == "engine":
        versions[0] = versions[0].model_copy(update={"engine_version": "future"})
    snapshot = snapshot.model_copy(
        update={"pipelines": pipelines, "pipeline_versions": versions, "workspaces": workspaces}
    )
    # When / Then validation rejects it for its own reason, even if the pipeline was never used.
    with pytest.raises(MaintenanceError, match=f"^{re.escape(CORRUPTIONS[corruption])}$"):
        validate_pipeline_catalog(snapshot, snapshot.workspaces)


def test_initial_job_pipeline_binding_must_match_saved_revision() -> None:
    # Given a saved revision whose initial job claims a different pipeline version.
    snapshot = history_backup()
    pipeline, versions = pipeline_catalog()
    snapshot = snapshot.model_copy(update={"pipelines": [pipeline], "pipeline_versions": versions})
    job = snapshot.jobs[0]
    initial = DatasetRevision.model_validate_json(job.payload_json).model_copy(
        update={
            "pipeline": PipelineRef(pipeline_id=pipeline.id, version=2),
        }
    )
    jobs = [job.model_copy(update={"payload_json": initial.model_dump_json()}), *snapshot.jobs[1:]]
    # When / Then job validation rejects the substituted execution input.
    with pytest.raises(MaintenanceError, match="job inputs"):
        validate_dataset_jobs(snapshot, jobs)
