from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import action_store, approval, source_policy
from harbor.action_contracts import (
    ActionTypeActivation,
    ActionTypeDefinition,
    ActionTypeEntry,
    ActivateActionType,
    SaveActionType,
)
from harbor.action_registry import BUILTINS
from harbor.action_rows import ActionTypeVersionRow
from harbor.api_contracts import ApprovalEligibility
from harbor.auth import Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.org_rules import HIGHER_TEAM_ONLY
from harbor.schemas import Proposal
from harbor.store import load_workspace
from harbor.viewer_workspace import lineage, own_impact, shown_proposal


def create_action_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/action-types")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.get("")
    async def list_types(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[ActionTypeEntry]:
        return await action_store.list_types(session)

    @router.get("/{action_id}/versions")
    async def versions(
        action_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[ActionTypeDefinition]:
        approval.require_proposer(user)
        found = await action_store.versions(session, action_id)
        if not found:
            raise HTTPException(404, "Action type not found")
        return found

    @router.get("/{action_id}/versions/{version}/approval")
    async def version_approval(
        action_id: str,
        version: Annotated[int, Path(ge=1)],
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ApprovalEligibility:
        member = approval.require_proposer(user)
        author = (
            None
            if action_id in BUILTINS
            else await session.scalar(
                select(ActionTypeVersionRow.created_by).where(
                    ActionTypeVersionRow.id == action_id, ActionTypeVersionRow.version == version
                )
            )
        )
        item = (
            None
            if author is None
            else approval.creator_item("action_type_version", f"{action_id}:{version}", author)
        )
        if not approval.capable(member):  # before the built-in and existence checks (D-37)
            reason = (await approval.org_decision(session, member, item)).reason if item else None
            return ApprovalEligibility(can_approve=False, reason=reason or HIGHER_TEAM_ONLY)
        if action_id in BUILTINS:
            raise HTTPException(409, "Built-in action types are always active")
        if item is None:
            raise HTTPException(404, "Action type version not found")
        status = await approval.approver_status(session, member, item, reads_all=True)
        return ApprovalEligibility(can_approve=status.can_approve, reason=status.reason)

    @router.post("/{action_id}/versions", status_code=201)
    async def save(
        action_id: str,
        payload: SaveActionType,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ActionTypeDefinition:
        member = approval.require_proposer(user)
        return await action_store.save_version(session, action_id, payload, member.id)

    @router.post("/{action_id}/activation")
    async def activation(
        action_id: str,
        payload: ActivateActionType,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ActionTypeEntry:
        return await action_store.activate(session, action_id, payload, user)

    @router.get("/{action_id}/activations")
    async def activations(
        action_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[ActionTypeActivation]:
        return await action_store.activations(session, action_id)

    @router.get("/{action_id}/log")
    async def log(
        action_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[Proposal]:
        workspace = await load_workspace(session, ontology=False)
        if not await action_store.versions(session, action_id):
            raise HTTPException(404, "Action type not found")
        visibility = await source_policy.visibility_for(session, user)
        seen = await lineage(session, visibility, user)
        return sorted(
            (
                own_impact(shown, user.id)
                for p in workspace.proposals
                if p.action == action_id and (shown := shown_proposal(p, seen)) is not None
            ),
            key=lambda p: p.proposed_at or "",
            reverse=True,
        )

    return router
