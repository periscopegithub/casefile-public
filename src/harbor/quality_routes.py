from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Depends, Path

from harbor import approval
from harbor.api_contracts import ApprovalEligibility
from harbor.dataset_records import IngestionSession, get_dataset
from harbor.quality_contracts import (
    ActivateQualityPolicy,
    ActiveQualityPolicy,
    QualityPolicyVersion,
    SaveQualityPolicy,
)
from harbor.quality_store import (
    activate_quality_policy,
    get_active_policy,
    get_quality_policy,
    list_quality_policies,
    save_quality_policy,
)

if TYPE_CHECKING:
    from harbor.dataset_routes import ScopeProvider


def quality_router(provider: "ScopeProvider") -> APIRouter:
    router = APIRouter()

    @router.get("/{dataset_id}/quality-policies")
    async def policies(
        dataset_id: str,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> list[QualityPolicyVersion]:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        return await list_quality_policies(scope.session, dataset)

    @router.post("/{dataset_id}/quality-policies", status_code=201)
    async def save(
        dataset_id: str,
        payload: SaveQualityPolicy,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> QualityPolicyVersion:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        return await save_quality_policy(scope, dataset, payload)

    @router.get("/{dataset_id}/quality-policies/{version}")
    async def detail(
        dataset_id: str,
        version: Annotated[int, Path(ge=1)],
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> QualityPolicyVersion:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        return await get_quality_policy(scope.session, dataset, version)

    @router.get("/{dataset_id}/quality-policies/{version}/approval")
    async def activation_approval(
        dataset_id: str,
        version: Annotated[int, Path(ge=1)],
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> ApprovalEligibility:
        member = approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        policy = await get_quality_policy(scope.session, dataset, version)
        item = approval.creator_item(
            "quality_policy", f"{policy.dataset_id}:{policy.version}", policy.created_by
        )
        status = await approval.approver_status(scope.session, member, item, reads_all=True)
        return ApprovalEligibility(can_approve=status.can_approve, reason=status.reason)

    @router.get("/{dataset_id}/quality-policy")
    async def active(
        dataset_id: str,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> ActiveQualityPolicy:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        policy = await get_active_policy(scope.session, dataset)
        return ActiveQualityPolicy(active_version=policy.version if policy else None)

    @router.post("/{dataset_id}/quality-policies/{version}/activate")
    async def activate(
        dataset_id: str,
        version: Annotated[int, Path(ge=1)],
        payload: ActivateQualityPolicy,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> ActiveQualityPolicy:
        dataset = await get_dataset(scope.session, dataset_id)
        return await activate_quality_policy(
            scope,
            await get_quality_policy(scope.session, dataset, version),
            payload,
        )

    return router
