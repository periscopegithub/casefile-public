import json
from base64 import b64decode
from hashlib import sha256

import pytest
from test_quality_backup_fixtures import quality_history

from harbor.dataset_backup_validation import validate_dataset_jobs, validate_datasets
from harbor.dataset_contracts import DatasetRevision
from harbor.maintenance import Backup, MaintenanceError
from harbor.quality_backup_validation import revision_quality, validate_quality_jobs


def validate(snapshot: Backup) -> None:
    validate_datasets(
        snapshot,
        snapshot.workspaces,
        {digest: b64decode(value) for digest, value in snapshot.files.items()},
    )
    validate_dataset_jobs(snapshot, snapshot.jobs)
    validate_quality_jobs(snapshot, snapshot.jobs)


def test_quality_history_replays_with_old_reports_and_new_active_policy() -> None:
    snapshot = quality_history()
    validate(snapshot)
    assert snapshot.quality_policy_states[0].active_version == 2
    assert {item.revision.quality_policy_version for item in snapshot.dataset_revisions} == {1}
    assert snapshot.dataset_revisions[0].revision.acknowledged_warning_ids == ["count"]


@pytest.mark.parametrize("version", range(2, 11))
def test_quality_content_cannot_be_disguised_as_legacy(version: int) -> None:
    values = quality_history().model_dump(mode="json")
    values["version"] = version
    with pytest.raises(MaintenanceError, match="format 11"):
        Backup.model_validate(values)


REPLAY = "Quality report differs from its policy and original source replay"
DUPLICATE = "Duplicate dataset archive identifier"
POINTERS = "Active quality pointers differ from activation history"
HISTORY = "Quality activation history is inconsistent"
MISSING_POLICY = "Activation references a missing quality policy"
ACKNOWLEDGEMENT = "Approved quality warnings lack exact acknowledgement"
REJECTIONS = {
    "policy-scope": "Quality policy references a missing dataset",
    "policy-body": REPLAY,
    "policy-missing": MISSING_POLICY,
    "policy-duplicate": DUPLICATE,
    "request-duplicate": DUPLICATE,
    "pointer-missing": POINTERS,
    "pointer-version": POINTERS,
    "pointer-duplicate": DUPLICATE,
    "activation-missing": POINTERS,
    "activation-order": HISTORY,
    "activation-workspace-version": HISTORY,
    "activation-policy": MISSING_POLICY,
    "activation-duplicate": DUPLICATE,
    "revision-policy": "Revision quality policy was not active at its pinned workspace version",
    "report-missing": REPLAY,
    "report-digest": REPLAY,
    "preview-report": REPLAY,
    "report-version": REPLAY,
    "report-status-rehashed": REPLAY,
    "report-affected-row": REPLAY,
    "report-evaluator": REPLAY,
    "ack-missing": ACKNOWLEDGEMENT,
    "ack-extra": ACKNOWLEDGEMENT,
}


@pytest.mark.parametrize("corruption", list(REJECTIONS))
def test_quality_tampering_is_rejected(corruption: str) -> None:
    values = quality_history().model_dump(mode="json")
    policies = values["quality_policies"]
    activations = values["quality_policy_activations"]
    states = values["quality_policy_states"]
    item = values["dataset_revisions"][0]
    revision = item["revision"]
    report = revision["quality_report"]
    match corruption:
        case "policy-scope":
            policies[0]["dataset_id"] = "absent"
        case "policy-body":
            policies[0]["checks"][0]["maximum"] = 20
        case "policy-missing":
            policies.pop(0)
        case "policy-duplicate":
            policies.append(policies[0])
        case "request-duplicate":
            policies[1]["request_id"] = policies[0]["request_id"]
        case "pointer-missing":
            states.clear()
        case "pointer-version":
            states[0]["active_version"] = 3
        case "pointer-duplicate":
            states.append(states[0])
        case "activation-missing":
            activations.clear()
        case "activation-order":
            activations[1]["expected_active_version"] = 3
        case "activation-workspace-version":
            activations[1]["applied_version"] = 100
        case "activation-policy":
            activations[1]["version"] = 99
        case "activation-duplicate":
            activations.append(activations[0])
        case "revision-policy":
            revision["quality_policy_version"] = 99
        case "report-missing":
            revision["quality_report"] = None
        case "report-digest":
            report["digest"] = "0" * 64
        case "preview-report":
            item["preview"]["quality_report"] = None
        case "report-version":
            report["policy_version"] = 2
        case "report-status-rehashed":
            report["results"][1]["status"] = "passed"
            canonical = json.dumps(
                {k: v for k, v in report.items() if k != "digest"},
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            report["digest"] = sha256(canonical.encode()).hexdigest()
            item["preview"]["quality_report"] = report
        case "report-affected-row":
            report["results"][0]["affected_rows"] = [
                {"row_number": 99, "locator": "bad", "source_id": "bad"}
            ]
        case "report-evaluator":
            report["evaluator_version"] = "future"
        case "ack-missing":
            revision["acknowledged_warning_ids"] = []
        case "ack-extra":
            revision["acknowledged_warning_ids"] = ["count", "age"]
    with pytest.raises(MaintenanceError, match=REJECTIONS[corruption]):
        validate(Backup.model_validate(values))


def test_job_policy_binding_must_equal_revision() -> None:
    snapshot = quality_history()
    job = snapshot.jobs[0]
    initial = DatasetRevision.model_validate_json(job.payload_json).model_copy(
        update={"quality_policy_version": 2}
    )
    jobs = [job.model_copy(update={"payload_json": initial.model_dump_json()}), *snapshot.jobs[1:]]
    with pytest.raises(MaintenanceError, match="quality policy"):
        validate_quality_jobs(snapshot, jobs)


@pytest.mark.parametrize("pin", [None, 2, 3])
def test_revision_rejects_null_future_and_never_activated_policy(pin: int | None) -> None:
    snapshot = quality_history()
    revision = snapshot.dataset_revisions[0].revision.model_copy(
        update={"quality_policy_version": pin}
    )
    with pytest.raises(MaintenanceError, match="not active"):
        revision_quality(snapshot, revision)


def test_revision_before_activation_requires_null_policy() -> None:
    snapshot = quality_history()
    revision = snapshot.dataset_revisions[0].revision.model_copy(
        update={
            "expected_version": 1,
            "quality_policy_version": None,
        }
    )
    assert revision_quality(snapshot, revision) is None
    with pytest.raises(MaintenanceError, match="not active"):
        revision_quality(snapshot, revision.model_copy(update={"quality_policy_version": 1}))


@pytest.mark.parametrize(
    "operation",
    [
        "dataset.quality.activated",
        "dataset.quality.warnings_acknowledged",
    ],
)
def test_quality_audit_events_must_be_preserved(operation: str) -> None:
    snapshot = quality_history()
    workspace = snapshot.workspaces[0]
    broken = snapshot.model_copy(
        update={
            "workspaces": [
                workspace.model_copy(
                    update={
                        "audit": [
                            event for event in workspace.audit if event.operation != operation
                        ],
                    }
                )
            ]
        }
    )
    with pytest.raises(MaintenanceError, match="audit event"):
        validate(broken)


def test_job_cannot_smuggle_a_quality_report() -> None:
    snapshot = quality_history()
    job = snapshot.jobs[0]
    initial = DatasetRevision.model_validate_json(job.payload_json).model_copy(
        update={
            "quality_report": snapshot.dataset_revisions[0].revision.quality_report,
        }
    )
    with pytest.raises(MaintenanceError, match="Initial job"):
        validate_quality_jobs(
            snapshot, [job.model_copy(update={"payload_json": initial.model_dump_json()})]
        )
