# Who may propose (plan D10) and who may approve what (D9). Every decision path calls
# require_capable before it shows the item, then require_approver under org_store.share_lock.
from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store
from harbor.auth import Identity, Member, require_member
from harbor.ontology_writes import ROOT_SOURCE
from harbor.org_rules import (
    CANNOT_READ_ALL,
    HIGHER_TEAM_ONLY,
    NO_TEAM,
    Decision,
    OrgTree,
    Rule,
    approval_decision,
    approve_capable,
)
from harbor.schemas import Proposal

ItemKind = Literal[
    "proposal",
    "dataset_revision",
    "action_type_version",
    "trigger_version",
    "quality_policy",
    "summary_run",
    "import_batch",
]


@dataclass(frozen=True, slots=True)
class ApprovalItem:
    kind: ItemKind
    id: str
    proposer: str
    team_id: str | None = None
    recorded: bool = False


@dataclass(frozen=True, slots=True)
class ApprovalStatus:
    can_approve: bool
    reason: str | None
    rule: Rule | None
    org_allowed: bool


def require_proposer(user: Identity) -> Member:
    if not isinstance(user, Member) or user.team is None:
        raise HTTPException(403, NO_TEAM)
    return user


def capable(member: Member) -> bool:
    return member.team is not None and approve_capable(member.team)


async def lock_approver(session: AsyncSession, user: Identity) -> Member:
    """The org lock in share mode, then the approver's users row (the order of D-13)."""
    await org_store.share_lock(session)
    return await require_member(session, user, lock=True)


def proposal_item(proposal: Proposal) -> ApprovalItem:
    # A proposal restored from before the field existed counts as the root's (D-2).
    team_id = proposal.proposer_team_id or ROOT_SOURCE
    return ApprovalItem("proposal", proposal.id, proposal.proposed_by, team_id, recorded=True)


def creator_item(kind: ItemKind, item_id: str, created_by: str | None) -> ApprovalItem:
    return ApprovalItem(kind, item_id, created_by or "")


async def proposer_team(session: AsyncSession, item: ApprovalItem) -> str | None:
    if item.recorded:
        return item.team_id
    if not item.proposer:
        return None
    record = await org_store.user_record(session, item.proposer)
    return None if record is None or record.team is None else record.team.id


async def org_decision(
    session: AsyncSession, member: Member, item: ApprovalItem, *, tree: OrgTree | None = None
) -> Decision:
    return approval_decision(
        tree or await org_store.load_tree(session),
        item.proposer,
        await proposer_team(session, item),
        member.id,
        member.team.id if member.team else None,
        True,
    )


async def approver_status(
    session: AsyncSession,
    member: Member,
    item: ApprovalItem,
    *,
    reads_all: bool,
    tree: OrgTree | None = None,
) -> ApprovalStatus:
    decision = await org_decision(session, member, item, tree=tree)
    if not decision.allowed:
        return ApprovalStatus(False, decision.reason, None, False)
    if not reads_all:
        return ApprovalStatus(False, CANNOT_READ_ALL, decision.rule, True)
    return ApprovalStatus(True, None, decision.rule, True)


async def require_approver(
    session: AsyncSession, member: Member, item: ApprovalItem, *, reads_all: bool
) -> ApprovalStatus:
    status = await approver_status(session, member, item, reads_all=reads_all)
    if not status.can_approve:
        raise HTTPException(403, status.reason)
    return status


async def require_capable(
    session: AsyncSession, member: Member, item: ApprovalItem | None, *, shown: bool
) -> None:
    """A Team that can't approve is refused before the item's existence shows (D-4)."""
    if capable(member):
        return
    if item is not None and (shown or item.proposer == member.id):
        reason = (await org_decision(session, member, item)).reason
        raise HTTPException(403, reason or HIGHER_TEAM_ONLY)
    raise HTTPException(403, HIGHER_TEAM_ONLY)
