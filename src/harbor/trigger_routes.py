from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval, source_policy, trigger_store
from harbor.api_contracts import ApprovalEligibility
from harbor.auth import Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.org_rules import HIGHER_TEAM_ONLY
from harbor.trigger_contracts import (
    ActivateTrigger,
    SaveTrigger,
    TriggerDefinition,
    TriggerEntry,
    TriggerFiring,
)


def create_trigger_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/triggers")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.get("")
    async def triggers(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[TriggerEntry]:
        visibility = await source_policy.visibility_for(session, user)
        return await trigger_store.list_triggers(session, visibility)

    @router.get("/{trigger_id}/versions")
    async def versions(
        trigger_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[TriggerDefinition]:
        visibility = await source_policy.visibility_for(session, user)
        return await trigger_store.versions(session, trigger_id, visibility)

    @router.get("/{trigger_id}/versions/{version}/approval")
    async def version_approval(
        trigger_id: str,
        version: Annotated[int, Path(ge=1)],
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ApprovalEligibility:
        member = approval.require_proposer(user)
        author = await trigger_store.version_author(session, trigger_id, version)
        item = (
            None
            if author is None
            else approval.creator_item("trigger_version", f"{trigger_id}:{version}", author)
        )
        if not approval.capable(member):  # before existence shows, as require_capable (D-37)
            reason = (await approval.org_decision(session, member, item)).reason if item else None
            return ApprovalEligibility(can_approve=False, reason=reason or HIGHER_TEAM_ONLY)
        definition = await trigger_store.stored(session, trigger_id, version)
        if item is None or definition is None:
            raise HTTPException(404, "Trigger version not found")
        reads = await trigger_store.reads_named(session, member, definition)
        status = await approval.approver_status(session, member, item, reads_all=reads)
        return ApprovalEligibility(can_approve=status.can_approve, reason=status.reason)

    @router.post("/{trigger_id}/versions", status_code=201)
    async def save(
        trigger_id: str,
        payload: SaveTrigger,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> TriggerDefinition:
        return await trigger_store.save_version(session, trigger_id, payload, user.id)

    @router.post("/{trigger_id}/activation")
    async def activation(
        trigger_id: str,
        payload: ActivateTrigger,
        user: Annotated[Member, Depends(identity)],
    ) -> TriggerEntry:
        async with database.sessions.begin() as session:
            await trigger_store.activate(session, trigger_id, payload, user)
        async with database.sessions() as session:
            visibility = await source_policy.visibility_for(session, user)
            entries = await trigger_store.list_triggers(session, visibility)
        return next(e for e in entries if e.definition.id == trigger_id)

    @router.get("/{trigger_id}/firings")
    async def firings(
        trigger_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> list[TriggerFiring]:
        visibility = await source_policy.visibility_for(session, user)
        return await trigger_store.firings(session, trigger_id, visibility, limit, user)

    return router
