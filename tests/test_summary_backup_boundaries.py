from base64 import b64decode
from dataclasses import replace
from hashlib import sha256
from uuid import uuid4

import pytest
from test_join_backup_fixtures import joined_history
from test_quality_backup_fixtures import quality_history
from test_summary_backup_integrity import queued_history
from test_summary_backup_result import published_history, ready_history

from harbor.dataset_parser import DatasetError, parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.maintenance import Backup, MaintenanceError
from harbor.store import audit
from harbor.summary_backup import BackupSummaryRun
from harbor.summary_backup_validation import validate_summaries
from harbor.summary_review import BINDING_FIELDS, publication_sha256
from harbor.summary_run_contracts import SummaryDecision, canonical_sha256
from harbor.summary_snapshot_build import SummarySnapshotInput, build_summary_input


def attach_summary(archive: Backup, revision_id: str) -> Backup:
    template = queued_history()
    revision = next(r.revision for r in archive.dataset_revisions if r.revision.id == revision_id)
    version = template.summary_versions[0].model_copy(update={"dataset_id": revision.dataset_id})
    run = template.summary_runs[0].run.model_copy(
        update={
            "dataset_id": revision.dataset_id,
            "input_revision_id": revision_id,
            "expected_version": archive.workspaces[0].meta.version,
        }
    )
    return ready_history(
        archive.model_copy(
            update={
                "version": 12,
                "summaries": template.summaries,
                "summary_versions": [version],
                "summary_runs": [BackupSummaryRun(run=run)],
                "jobs": [*archive.jobs, template.jobs[-1]],
            }
        )
    )


@pytest.mark.parametrize("transformed", [False, True])
def test_archived_join_replays_reference_recipe_and_exact_excerpts(transformed: bool) -> None:
    archive = attach_summary(joined_history(transformed_reference=transformed), "joined-revision")
    files = {key: b64decode(value) for key, value in archive.files.items()}
    validate_summaries(archive, files)
    rows = archive.summary_runs[0].run.source_rows
    assert rows[0].reference_source is not None
    assert rows[0].reference_source.revision_id == "revision-2"
    assert rows[0].reference_values is not None
    assert rows[1].reference_source is None
    assert (rows[0].reference_pipeline is not None) == transformed
    corrupt = rows[0].model_copy(
        update={
            "reference_source": rows[0].reference_source.model_copy(
                update={"quote": "unreviewed reference"},
            )
        }
    )
    run = archive.summary_runs[0].run.model_copy(update={"source_rows": (corrupt, *rows[1:])})
    archive = archive.model_copy(update={"summary_runs": [BackupSummaryRun(run=run)]})
    with pytest.raises(MaintenanceError, match="archived approved sources"):
        validate_summaries(archive, files)


def test_warning_acknowledgements_are_in_manifest_and_snapshot_binding() -> None:
    archive = attach_summary(quality_history(), "revision-1")
    run = archive.summary_runs[0].run
    assert run.input_manifest is not None
    assert run.input_manifest.acknowledged_warning_ids == ("count",)
    validate_summaries(archive, {key: b64decode(value) for key, value in archive.files.items()})
    manifest = run.input_manifest.model_copy(update={"acknowledged_warning_ids": ()})
    run = run.model_copy(
        update={
            "input_manifest": manifest,
            "manifest_sha256": canonical_sha256(manifest.model_dump(mode="json")),
        }
    )
    archive = archive.model_copy(update={"summary_runs": [BackupSummaryRun(run=run)]})
    with pytest.raises(MaintenanceError):
        validate_summaries(archive, {key: b64decode(value) for key, value in archive.files.items()})


@pytest.mark.parametrize("padding,accepted", [(100, True), (2000, False)])
def test_source_lineage_has_separate_bounded_budget(padding: int, accepted: bool) -> None:
    archive = queued_history()
    item = archive.dataset_revisions[0]
    upload, mapping = archive.dataset_uploads[0], archive.dataset_mappings[0]
    raw = (
        "id,name,age,padding\n"
        + "".join(f"{index},Name,30,{'x' * padding}\n" for index in range(1000))
    ).encode()
    parsed = parse_upload(raw, "csv")
    digest = sha256(raw).hexdigest()
    upload = upload.model_copy(
        update={
            "source_sha256": digest,
            "size_bytes": len(raw),
            "fields": parsed.fields,
            "row_count": len(parsed.rows),
            "sample_rows": parsed.rows[:5],
        }
    )
    ontology = archive.workspaces[0].ontology
    assert ontology is not None
    context = PreviewContext(
        archive.datasets[0],
        upload,
        mapping.model_copy(update={"ignored_fields": ["padding"]}),
        ontology,
        [],
    )
    preview = build_preview(context, parsed)
    assert preview.errors == []
    revision = item.revision.model_copy(
        update={
            "source_sha256": digest,
            "preview_digest": preview_digest(context, preview, 1),
            "expected_version": 1,
        }
    )
    source = SummarySnapshotInput(context, revision, preview, raw)
    if accepted:
        assert len(build_summary_input(source).lineage) == 1000
    else:
        with pytest.raises(DatasetError, match="source lineage.*2 MiB"):
            build_summary_input(source)
    broken = replace(source, raw=raw + b"tamper")
    with pytest.raises(DatasetError, match="binding"):
        build_summary_input(broken)


@pytest.mark.parametrize("corruption", ["decision", "publication", "audit", "version", "reviewer"])
def test_published_decision_bindings_are_required(corruption: str) -> None:
    archive = published_history()
    item = archive.summary_runs[0]
    updates = {
        "decision": {"decision_sha256": "0" * 64},
        "publication": {"publication_id": "other"},
        "version": {"applied_version": 999},
        "reviewer": {"reviewed_by": "foreign"},
    }
    item = item.model_copy(update={"run": item.run.model_copy(update=updates.get(corruption, {}))})
    workspace = archive.workspaces[0]
    if corruption == "audit":
        workspace = workspace.model_copy(update={"audit": []})
    archive = archive.model_copy(update={"summary_runs": [item], "workspaces": [workspace]})
    with pytest.raises(MaintenanceError):
        validate_summaries(archive, {key: b64decode(value) for key, value in archive.files.items()})


def test_reused_publication_preserves_original_identity() -> None:
    archive = published_history()
    original = archive.summary_runs[0]
    run = original.run.model_copy(
        update={
            "id": "reuse",
            "job_id": "reuse",
            "request_id": uuid4(),
            "expected_version": archive.workspaces[0].meta.version,
        }
    )
    request = SummaryDecision.model_validate(
        {**run.model_dump(include=set(BINDING_FIELDS)), "request_id": uuid4(), "acknowledged": True}
    )
    run = run.model_copy(
        update={
            "decision_request_id": request.request_id,
            "decision_sha256": canonical_sha256(
                {"approve": True, "request": request.model_dump(mode="json")}
            ),
        }
    )
    initial = queued_history().summary_runs[0].run
    initial = initial.model_copy(
        update={
            **run.model_dump(
                include={
                    "id",
                    "job_id",
                    "request_id",
                    "expected_version",
                    "definition_sha256",
                }
            )
        }
    )
    job = archive.jobs[-1].model_copy(
        update={
            "id": run.id,
            "payload_json": initial.model_dump_json(),
            "deduplication_key": f"summary:{run.id}",
        }
    )
    workspace = archive.workspaces[0]
    archive = archive.model_copy(
        update={
            "summary_runs": [original, BackupSummaryRun(run=run)],
            "jobs": [*archive.jobs, job],
            "workspaces": [
                workspace.model_copy(
                    update={
                        "audit": [
                            *workspace.audit,
                            audit("reviewer", "summary.publication.reused", run.id),
                        ]
                    }
                )
            ],
        }
    )
    assert publication_sha256(run) == original.publication_sha256
    validate_summaries(archive, {key: b64decode(value) for key, value in archive.files.items()})
