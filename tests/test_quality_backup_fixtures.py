from base64 import b64decode
from uuid import uuid4

from dataset_backup_fixture import history_backup

from harbor.dataset_apply import apply_preview
from harbor.dataset_backup import BackupDatasetRevision
from harbor.dataset_contracts import DatasetIdentity
from harbor.dataset_parser import parse_upload
from harbor.dataset_preview import PreviewContext, build_preview, preview_digest
from harbor.maintenance import Backup
from harbor.quality_backup import BackupQualityState
from harbor.quality_contracts import (
    NumericRangeCheck,
    QualityPolicyActivation,
    QualityPolicyVersion,
    RowCountCheck,
)
from harbor.store import audit


def quality_history() -> Backup:
    original = history_backup()
    prior = original.workspaces[0]
    assert prior.ontology is not None
    stamp = "2026-09-26T00:00:00+00:00"
    policies = [
        QualityPolicyVersion(
            dataset_id="people",
            version=version,
            name=f"Quality {version}",
            checks=(
                NumericRangeCheck(
                    id="age",
                    name="Age bounds",
                    severity="blocking",
                    property_name="age",
                    minimum=0,
                    maximum=100,
                ),
                RowCountCheck(id="count", name="One row expected", severity="warning", maximum=1),
            ),
            request_id=uuid4(),
            created_by="reviewer",
            created_at=stamp,
        )
        for version in (1, 2, 3)
    ]
    workspace = prior.model_copy(
        update={
            "meta": prior.meta.model_copy(update={"version": 2}),
            "evidence": [],
            "audit": [],
            "ontology": prior.ontology.model_copy(
                update={"objects": [], "assertions": [], "links": []}
            ),
        }
    )
    identities: list[DatasetIdentity] = []
    revisions = []
    jobs = []
    for item, upload, job in zip(
        original.dataset_revisions, original.dataset_uploads, original.jobs, strict=True
    ):
        assert workspace.ontology is not None
        context = PreviewContext(
            original.datasets[0],
            upload,
            original.dataset_mappings[0],
            workspace.ontology,
            identities,
            quality_policy=policies[0],
        )
        parsed = parse_upload(b64decode(original.files[upload.source_sha256]), upload.format)
        preview = build_preview(context, parsed)
        assert preview.quality_report is not None
        revision = item.revision.model_copy(
            update={
                "expected_version": workspace.meta.version,
                "applied_version": workspace.meta.version + 1,
                "preview_digest": preview_digest(context, preview, workspace.meta.version),
                "counts": preview.counts,
                "changes": preview.changes,
                "errors": preview.errors,
                "quality_policy_version": 1,
                "quality_report": preview.quality_report,
                "acknowledged_warning_ids": [
                    r.check_id
                    for r in preview.quality_report.results
                    if r.severity == "warning" and r.status != "passed"
                ],
            }
        )
        workspace, changed = apply_preview(workspace, context, revision, parsed, preview)
        identities = [
            i for i in identities if i.source_id not in {c.source_id for c in changed}
        ] + changed
        revisions.append(BackupDatasetRevision(revision=revision, preview=preview))
        initial = revision.model_copy(
            update={
                "status": "queued",
                "preview_digest": "",
                "counts": {},
                "changes": [],
                "errors": [],
                "quality_report": None,
                "acknowledged_warning_ids": [],
                "applied_version": None,
                "reviewed_at": None,
                "reviewed_by": None,
                "decision_request_id": None,
            }
        )
        jobs.append(job.model_copy(update={"payload_json": initial.model_dump_json()}))
    activations = [
        QualityPolicyActivation(
            dataset_id="people",
            version=version,
            request_id=uuid4(),
            expected_version=expected,
            applied_version=expected + 1,
            expected_active_version=active,
            acknowledged=True,
            activated_by="reviewer",
            activated_at=stamp,
        )
        for version, expected, active in [(1, 1, None), (2, 4, 1)]
    ]
    workspace = workspace.model_copy(
        update={
            "meta": workspace.meta.model_copy(update={"version": 5}),
            "audit": [
                audit("reviewer", "dataset.quality.activated", "people:1"),
                audit("reviewer", "dataset.quality.activated", "people:2"),
                audit("reviewer", "dataset.quality.warnings_acknowledged", "revision-1"),
            ],
        }
    )
    return original.model_copy(
        update={
            "version": 11,
            "quality_policies": policies,
            "quality_policy_states": [BackupQualityState(dataset_id="people", active_version=2)],
            "quality_policy_activations": activations,
            "workspaces": [workspace],
            "dataset_revisions": revisions,
            "dataset_identities": identities,
            "jobs": jobs,
        }
    )
