from base64 import b64decode
from uuid import uuid4

import pytest
from test_summary_backup_integrity import queued_history

from harbor.maintenance import Backup, MaintenanceError
from harbor.store import audit
from harbor.summary_backup import BackupSummaryRun, archived_summary_input
from harbor.summary_backup_validation import validate_summaries
from harbor.summary_contracts import SumMeasure
from harbor.summary_engine import calculate_summary
from harbor.summary_review import BINDING_FIELDS, publication_sha256
from harbor.summary_run_contracts import SummaryDecision, canonical_sha256


def ready_history(archive: Backup | None = None) -> Backup:
    archive = archive or queued_history()
    definition = archive.summary_versions[0].model_copy(
        update={
            "measures": (SumMeasure(op="sum", name="total_age", property="age"),),
        }
    )
    initial = archive.summary_runs[0].run.model_copy(
        update={
            "definition_sha256": canonical_sha256(definition.model_dump(mode="json")),
        }
    )
    archive = archive.model_copy(update={"summary_versions": [definition]})
    source = archived_summary_input(
        archive, initial, {key: b64decode(value) for key, value in archive.files.items()}
    )
    result = calculate_summary(definition, source.records, source.properties)
    run = initial.model_copy(
        update={
            "status": "ready",
            "result": result,
            "input_manifest": source.manifest,
            "source_rows": tuple(source.lineage),
            "input_quality_report": source.revision.quality_report,
            "input_acknowledged_warning_ids": tuple(source.revision.acknowledged_warning_ids),
            "result_sha256": result.result_sha256,
            "lineage_sha256": result.lineage_sha256,
            "manifest_sha256": canonical_sha256(source.manifest.model_dump(mode="json")),
            "source_lineage_sha256": canonical_sha256(
                [item.model_dump(mode="json") for item in source.lineage]
            ),
        }
    )
    job = archive.jobs[-1].model_copy(
        update={
            "status": "completed",
            "payload_json": initial.model_dump_json(),
            "attempts": 1,
        }
    )
    return archive.model_copy(
        update={
            "summary_runs": [BackupSummaryRun(run=run)],
            "jobs": [*archive.jobs[:-1], job],
        }
    )


def published_history() -> Backup:
    archive = ready_history()
    run = archive.summary_runs[0].run
    request = SummaryDecision.model_validate(
        {
            **run.model_dump(include=set(BINDING_FIELDS)),
            "request_id": uuid4(),
            "acknowledged": True,
        }
    )
    run = run.model_copy(
        update={
            "status": "published",
            "reviewed_by": "reviewer",
            "reviewed_at": run.created_at,
            "decision_request_id": request.request_id,
            "decision_sha256": canonical_sha256(
                {
                    "approve": True,
                    "request": request.model_dump(mode="json"),
                }
            ),
            "publication_id": run.id,
            "applied_version": run.expected_version + 1,
        }
    )
    workspace = archive.workspaces[0]
    workspace = workspace.model_copy(
        update={
            "meta": workspace.meta.model_copy(update={"version": run.applied_version}),
            "audit": [*workspace.audit, audit("reviewer", "summary.published", run.id)],
        }
    )
    return archive.model_copy(
        update={
            "summary_runs": [BackupSummaryRun(run=run, publication_sha256=publication_sha256(run))],
            "workspaces": [workspace],
        }
    )


def test_result_replays_historical_revision_instead_of_latest_identity() -> None:
    archive = ready_history()
    validate_summaries(archive, {key: b64decode(value) for key, value in archive.files.items()})
    result = archive.summary_runs[0].run.result
    assert result is not None
    assert result.groups[0].measures[0].value == "70"
    assert result.input_rows == 2
    assert archive.dataset_identities[0].record.properties["age"] in {31, 40}


@pytest.mark.parametrize(
    "corruption",
    [
        "value",
        "result_hash",
        "lineage_hash",
        "source_quote",
        "raw_values",
        "source_digest",
        "record_id",
        "locator",
        "manifest",
        "source_hash",
        "quality",
        "warning_ids",
        "binding",
    ],
)
def test_result_and_lineage_tampering_rejected_even_with_rehashed_envelope(corruption: str) -> None:
    archive = ready_history()
    run = archive.summary_runs[0].run
    assert run.result is not None and run.input_manifest is not None
    row = run.source_rows[0]
    if corruption == "value":
        group = run.result.groups[0]
        result = run.result.model_copy(
            update={
                "groups": (
                    group.model_copy(
                        update={
                            "measures": (group.measures[0].model_copy(update={"value": "71"}),),
                        }
                    ),
                )
            }
        )
        run = run.model_copy(update={"result": result})
    if corruption in {"result_hash", "lineage_hash", "source_hash", "binding"}:
        field = {
            "result_hash": "result_sha256",
            "lineage_hash": "lineage_sha256",
            "source_hash": "source_lineage_sha256",
            "binding": "manifest_sha256",
        }[corruption]
        run = run.model_copy(update={field: "0" * 64})
    if corruption == "manifest":
        assert run.input_manifest is not None
        manifest = run.input_manifest.model_copy(update={"preview_digest": "0" * 64})
        run = run.model_copy(
            update={
                "input_manifest": manifest,
                "manifest_sha256": canonical_sha256(manifest.model_dump(mode="json")),
            }
        )
    if corruption in {"source_quote", "source_digest"}:
        row = row.model_copy(
            update={
                "source": row.source.model_copy(
                    update={
                        "quote": "forged" if corruption == "source_quote" else row.source.quote,
                        "source_sha256": "0" * 64
                        if corruption == "source_digest"
                        else row.source.source_sha256,
                    }
                )
            }
        )
    if corruption == "raw_values":
        row = row.model_copy(update={"raw_values": {"age": 99}})
    if corruption == "record_id":
        row = row.model_copy(update={"record_id": "foreign"})
    if corruption == "locator":
        row = row.model_copy(update={"locator": "foreign"})
    if corruption in {"quality", "warning_ids"}:
        run = run.model_copy(update={"input_acknowledged_warning_ids": ("forged",)})
    if row != run.source_rows[0]:
        rows = (row, *run.source_rows[1:])
        run = run.model_copy(
            update={
                "source_rows": rows,
                "source_lineage_sha256": canonical_sha256(
                    [value.model_dump(mode="json") for value in rows]
                ),
            }
        )
    archive = archive.model_copy(update={"summary_runs": [BackupSummaryRun(run=run)]})
    with pytest.raises(MaintenanceError):
        validate_summaries(archive, {key: b64decode(value) for key, value in archive.files.items()})


def test_publication_decision_and_audit_validate() -> None:
    archive = published_history()
    validate_summaries(archive, {key: b64decode(value) for key, value in archive.files.items()})
