from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.quality_contracts import QualityContract, QualityPolicyActivation, QualityPolicyVersion


class BackupQualityState(QualityContract):
    dataset_id: str
    active_version: int = Field(strict=True, ge=1)


class QualityArchive(QualityContract):
    quality_policies: list[QualityPolicyVersion] = Field(default_factory=list)
    quality_policy_states: list[BackupQualityState] = Field(default_factory=list)
    quality_policy_activations: list[QualityPolicyActivation] = Field(default_factory=list)


async def export_quality(session: AsyncSession) -> QualityArchive:
    from harbor.quality_rows import (
        QualityPolicyActivationRow,
        QualityPolicyRow,
        QualityPolicyStateRow,
    )

    return QualityArchive(
        quality_policies=[
            QualityPolicyVersion.model_validate_json(row.payload_json)
            for row in await session.scalars(
                select(QualityPolicyRow).order_by(
                    QualityPolicyRow.dataset_id, QualityPolicyRow.version
                )
            )
        ],
        quality_policy_states=[
            BackupQualityState.model_validate(row, from_attributes=True)
            for row in await session.scalars(
                select(QualityPolicyStateRow).order_by(QualityPolicyStateRow.dataset_id)
            )
        ],
        quality_policy_activations=[
            QualityPolicyActivation.model_validate_json(row.payload_json)
            for row in await session.scalars(
                select(QualityPolicyActivationRow).order_by(
                    QualityPolicyActivationRow.dataset_id,
                    QualityPolicyActivationRow.request_id,
                )
            )
        ],
    )


async def restore_quality(session: AsyncSession, archive: QualityArchive) -> None:
    from harbor.quality_rows import (
        QualityPolicyActivationRow,
        QualityPolicyRow,
        QualityPolicyStateRow,
    )

    for policy in archive.quality_policies:
        session.add(
            QualityPolicyRow(
                dataset_id=policy.dataset_id,
                version=policy.version,
                request_id=str(policy.request_id),
                payload_json=policy.model_dump_json(),
            )
        )
    await session.flush()
    for activation in archive.quality_policy_activations:
        session.add(
            QualityPolicyActivationRow(
                dataset_id=activation.dataset_id,
                request_id=str(activation.request_id),
                version=activation.version,
                payload_json=activation.model_dump_json(),
            )
        )
    for state in archive.quality_policy_states:
        session.add(QualityPolicyStateRow(**state.model_dump()))
