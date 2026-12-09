from dataclasses import replace

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval, source_policy, type_preview
from harbor.action_access import action_access
from harbor.action_engine import SOURCE_DATE_FUTURE, latest_today, normalise, prepare
from harbor.actions import propose, review
from harbor.assistant_origin import validate_assistant_origin
from harbor.auth import Identity
from harbor.requests import ProposalRequest
from harbor.schemas import Proposal, ProposalOrigin
from harbor.source_policy import require_visible_evidence
from harbor.store import append_audit, audit, save_workspace
from harbor.type_migration import type_label
from harbor.viewer_workspace import lineage, own_impact, shown_proposal


async def submit_proposal(
    session: AsyncSession,
    *,
    user: Identity,
    request: ProposalRequest,
    origin: ProposalOrigin | None = None,
) -> Proposal:
    workspace, locked = await action_access(session, user)
    member = approval.require_proposer(locked)
    request = normalise(request)
    if any(p.idempotency_key == request.idempotency_key for p in workspace.proposals):
        value = propose(workspace, request, user.id)
        replayed = next(p for p in value.proposals if p.idempotency_key == request.idempotency_key)
        visibility = await source_policy.visibility_for(session, member)
        shown = shown_proposal(replayed, await lineage(session, visibility, member))
        if shown is None:
            raise HTTPException(404, "Proposal not found")
        return own_impact(shown, user.id)
    if request.source_date is not None and request.source_date > latest_today():
        raise HTTPException(422, SOURCE_DATE_FUTURE)
    answer = None
    if request.origin is not None:
        answer = await validate_assistant_origin(session, member, request)
    visibility = await source_policy.visibility_for(session, member)
    await require_visible_evidence(session, visibility, request.evidence_ids)
    prepared = await prepare(session, workspace, request, visibility=visibility)
    if prepared.changes is not None and prepared.changes.type_change is not None:
        change = prepared.changes.type_change
        impact = await type_preview.preview(session, workspace, change, visibility, user.id)
        prepared = replace(
            prepared,
            changes=prepared.changes.model_copy(
                update={
                    "type_change": change.model_copy(
                        update={"impact_at_proposal": impact.model_dump(mode="json")}
                    )
                }
            ),
        )
    value = propose(
        prepared.workspace,
        prepared.request,
        user.id,
        action_version=prepared.definition.version,
        changes=prepared.changes,
        citation=prepared.citation,
        origin=answer or origin,
        proposer_team_id=member.team.id if member.team else None,
    )
    created = next(p for p in value.proposals if p.idempotency_key == request.idempotency_key)
    if prepared.changes is not None and prepared.changes.type_change is not None:
        value = append_audit(
            value, audit(user.id, "type.proposed", type_label(prepared.changes.type_change))
        )
    if prepared.definition.review == "automatic":
        value = review(value, created.id, "automatic", approve=True)
    await save_workspace(session, value)
    return own_impact(next(p for p in value.proposals if p.id == created.id), user.id)
