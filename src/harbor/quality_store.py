from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval
from harbor.database import now
from harbor.quality_contracts import (
    ActivateQualityPolicy,
    ActiveQualityPolicy,
    QualityPolicyActivation,
    QualityPolicyVersion,
    SaveQualityPolicy,
)
from harbor.quality_rows import QualityPolicyActivationRow, QualityPolicyRow, QualityPolicyStateRow
from harbor.store import (
    append_audit,
    audit,
    locked_workspace_row,
    workspace_from_row,
    write_workspace_row,
)

if TYPE_CHECKING:
    from harbor.dataset_contracts import Dataset
    from harbor.dataset_records import IngestionSession


async def get_quality_policy(
    session: AsyncSession,
    dataset: Dataset,
    version: int,
) -> QualityPolicyVersion:
    row = await session.get(QualityPolicyRow, (dataset.id, version))
    if row is None:
        raise HTTPException(404, "Quality policy version not found")
    return QualityPolicyVersion.model_validate_json(row.payload_json)


async def get_active_policy(session: AsyncSession, dataset: Dataset) -> QualityPolicyVersion | None:
    row = await session.get(QualityPolicyStateRow, dataset.id)
    return await get_quality_policy(session, dataset, row.active_version) if row else None


async def list_quality_policies(
    session: AsyncSession, dataset: Dataset
) -> list[QualityPolicyVersion]:
    rows = await session.scalars(
        select(QualityPolicyRow)
        .where(
            QualityPolicyRow.dataset_id == dataset.id,
        )
        .order_by(QualityPolicyRow.version.desc())
    )
    return [QualityPolicyVersion.model_validate_json(row.payload_json) for row in rows]


async def save_quality_policy(
    scope: IngestionSession,
    dataset: Dataset,
    request: SaveQualityPolicy,
) -> QualityPolicyVersion:
    approval.require_proposer(scope.user)
    workspace_row = await locked_workspace_row(scope.session)
    existing = await list_quality_policies(scope.session, dataset)
    for value in existing:
        if value.request_id == request.request_id:
            previous = SaveQualityPolicy.model_validate(
                value.model_dump(include=set(SaveQualityPolicy.model_fields))
            )
            if previous.model_dump_json() != request.model_dump_json():
                raise HTTPException(409, "Request ID already used for another quality policy")
            return value
    value = QualityPolicyVersion(
        **request.model_dump(),
        dataset_id=dataset.id,
        version=max((p.version for p in existing), default=0) + 1,
        created_by=scope.user.id,
        created_at=now().isoformat(),
    )
    scope.session.add(
        QualityPolicyRow(
            dataset_id=value.dataset_id,
            version=value.version,
            request_id=str(value.request_id),
            payload_json=value.model_dump_json(),
        )
    )
    workspace = workspace_from_row(workspace_row)
    write_workspace_row(
        workspace_row,
        append_audit(
            workspace,
            audit(
                scope.user.id,
                "dataset.quality.saved",
                f"{dataset.id}:{value.version}",
            ),
        ),
    )
    await scope.session.flush()
    return value


async def activate_quality_policy(
    scope: IngestionSession,
    policy: QualityPolicyVersion,
    request: ActivateQualityPolicy,
) -> ActiveQualityPolicy:
    from harbor.dataset_records import get_dataset

    member = approval.require_proposer(scope.user)
    item = approval.creator_item(
        "quality_policy", f"{policy.dataset_id}:{policy.version}", policy.created_by
    )
    await approval.require_capable(scope.session, member, item, shown=True)
    await approval.require_approver(scope.session, member, item, reads_all=True)
    dataset = await get_dataset(scope.session, policy.dataset_id)
    workspace_row = await locked_workspace_row(scope.session)
    stored = await get_quality_policy(scope.session, dataset, policy.version)
    if stored.model_dump_json() != policy.model_dump_json():
        raise HTTPException(409, "Quality policy version changed")
    prior = await scope.session.get(
        QualityPolicyActivationRow,
        (
            dataset.id,
            str(request.request_id),
        ),
    )
    if prior is not None:
        previous = QualityPolicyActivation.model_validate_json(prior.payload_json)
        original = ActivateQualityPolicy.model_validate(
            previous.model_dump(include=set(ActivateQualityPolicy.model_fields))
        )
        if (
            previous.version != policy.version
            or original != request
            or previous.activated_by != member.id
        ):
            raise HTTPException(409, "Request ID already used for another activation")
        return ActiveQualityPolicy(active_version=previous.version)
    workspace = workspace_from_row(workspace_row)
    state = await scope.session.get(QualityPolicyStateRow, dataset.id, populate_existing=True)
    active_version = state.active_version if state else None
    if (
        request.expected_version != workspace.meta.version
        or request.expected_active_version != active_version
    ):
        raise HTTPException(
            409, "Workspace or active quality policy changed; reload before activation"
        )
    if active_version == policy.version:
        raise HTTPException(409, "Quality policy is already active")
    applied_version = workspace.meta.version + 1
    updated = workspace.model_copy(
        update={
            "meta": workspace.meta.model_copy(update={"version": applied_version}),
        }
    )
    write_workspace_row(
        workspace_row,
        append_audit(
            updated,
            audit(
                scope.user.id,
                "dataset.quality.activated",
                f"{dataset.id}:{policy.version}",
            ),
        ),
    )
    if state is None:
        scope.session.add(
            QualityPolicyStateRow(
                dataset_id=dataset.id,
                active_version=policy.version,
            )
        )
    else:
        state.active_version = policy.version
    activation = QualityPolicyActivation(
        **request.model_dump(),
        dataset_id=dataset.id,
        version=policy.version,
        activated_by=scope.user.id,
        activated_at=now().isoformat(),
        applied_version=applied_version,
    )
    scope.session.add(
        QualityPolicyActivationRow(
            dataset_id=dataset.id,
            request_id=str(request.request_id),
            version=policy.version,
            payload_json=activation.model_dump_json(),
        )
    )
    await scope.session.flush()
    return ActiveQualityPolicy(active_version=policy.version)
