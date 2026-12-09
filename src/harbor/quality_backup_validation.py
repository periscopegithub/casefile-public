from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from harbor.dataset_contracts import DatasetRevision
from harbor.import_backup import MaintenanceError
from harbor.quality_contracts import QualityPolicyVersion
from harbor.schemas import Workspace

if TYPE_CHECKING:
    from harbor.dataset_backup import DatasetArchive
    from harbor.dataset_backup_validation import ArchivedJob


def validate_quality_format(
    archive: DatasetArchive, version: int, jobs: Sequence[ArchivedJob]
) -> None:
    if version >= 11:
        return
    revisions = [item.revision for item in archive.dataset_revisions]
    revisions.extend(
        DatasetRevision.model_validate_json(job.payload_json)
        for job in jobs
        if job.kind == "dataset_preview"
    )
    if (
        archive.quality_policies
        or archive.quality_policy_states
        or archive.quality_policy_activations
        or any(
            r.quality_policy_version is not None
            or r.quality_report is not None
            or r.acknowledged_warning_ids
            for r in revisions
        )
        or any(item.preview.quality_report is not None for item in archive.dataset_revisions)
    ):
        raise MaintenanceError("Quality content requires backup format 11")


def revision_quality(
    archive: DatasetArchive, revision: DatasetRevision
) -> QualityPolicyVersion | None:
    activations = [
        activation
        for activation in archive.quality_policy_activations
        if activation.dataset_id == revision.dataset_id
        and activation.applied_version <= revision.expected_version
    ]
    active = max(activations, key=lambda activation: activation.applied_version, default=None)
    if revision.quality_policy_version != (active.version if active else None):
        raise MaintenanceError(
            "Revision quality policy was not active at its pinned workspace version"
        )
    if revision.quality_policy_version is None:
        return None
    policy = next(
        (
            policy
            for policy in archive.quality_policies
            if (policy.dataset_id, policy.version)
            == (revision.dataset_id, revision.quality_policy_version)
        ),
        None,
    )
    if policy is None:
        raise MaintenanceError("Revision references a missing or out-of-scope quality policy")
    return policy


def validate_quality_jobs(archive: DatasetArchive, jobs: Sequence[ArchivedJob]) -> None:
    initial = {
        job.id: DatasetRevision.model_validate_json(job.payload_json)
        for job in jobs
        if job.kind == "dataset_preview"
    }
    for revision in initial.values():
        revision_quality(archive, revision)
        if revision.quality_report is not None or revision.acknowledged_warning_ids:
            raise MaintenanceError(
                "Initial job contains an unevaluated quality report or acknowledgement"
            )
    for item in archive.dataset_revisions:
        job = initial.get(item.revision.job_id)
        if job is None or job.quality_policy_version != item.revision.quality_policy_version:
            raise MaintenanceError("Revision job quality policy differs from saved revision")


def validate_quality_catalog(archive: DatasetArchive, workspaces: Sequence[Workspace]) -> None:
    from harbor.dataset_backup_validation import require_unique

    workspace = workspaces[0] if workspaces else None
    datasets = {dataset.id for dataset in archive.datasets}
    policies = {(p.dataset_id, p.version): p for p in archive.quality_policies}
    require_unique([(p.dataset_id, str(p.version)) for p in archive.quality_policies])
    require_unique([(p.dataset_id, str(p.request_id)) for p in archive.quality_policies])
    require_unique([(s.dataset_id,) for s in archive.quality_policy_states])
    require_unique([(a.dataset_id, str(a.request_id)) for a in archive.quality_policy_activations])
    for policy in archive.quality_policies:
        if policy.dataset_id not in datasets:
            raise MaintenanceError("Quality policy references a missing dataset")
    active: dict[str, int] = {}
    occupied = {
        item.revision.expected_version
        for item in archive.dataset_revisions
        if item.revision.status == "approved"
    } | {
        proposal.expected_version
        for workspace in workspaces
        for proposal in workspace.proposals
        if proposal.status == "approved"
    }
    for activation in sorted(archive.quality_policy_activations, key=lambda a: a.applied_version):
        key = activation.dataset_id
        if (key, activation.version) not in policies:
            raise MaintenanceError("Activation references a missing quality policy")
        if (
            activation.expected_active_version != active.get(key)
            or activation.version == active.get(key)
            or activation.applied_version != activation.expected_version + 1
            or workspace is None
            or activation.applied_version > workspace.meta.version
            or activation.expected_version in occupied
        ):
            raise MaintenanceError("Quality activation history is inconsistent")
        occupied.add(activation.expected_version)
        active[key] = activation.version
        if not any(
            event.operation == "dataset.quality.activated"
            and event.target_id == f"{activation.dataset_id}:{activation.version}"
            and event.actor == activation.activated_by
            and event.outcome == "success"
            for event in workspace.audit
        ):
            raise MaintenanceError("Quality activation has no matching audit event")
    states = {s.dataset_id: s.active_version for s in archive.quality_policy_states}
    if states != active:
        raise MaintenanceError("Active quality pointers differ from activation history")
    for key, version in states.items():
        if (key, version) not in policies:
            raise MaintenanceError("Active quality pointer references a missing policy")
    for item in archive.dataset_revisions:
        revision = item.revision
        if revision.acknowledged_warning_ids and (
            workspace is None
            or not any(
                event.operation == "dataset.quality.warnings_acknowledged"
                and event.target_id == revision.id
                and event.actor == revision.reviewed_by
                and event.outcome == "success"
                for event in workspace.audit
            )
        ):
            raise MaintenanceError("Quality warning acknowledgement has no matching audit event")
