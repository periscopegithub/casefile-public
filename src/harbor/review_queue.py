from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval, org_store, source_policy
from harbor.api_contracts import QueueItem, QueueProposer, QueueTab, ReviewQueue
from harbor.auth import Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_writes import ROOT_SOURCE
from harbor.org_rules import OrgTree, team_label
from harbor.schemas import Proposal
from harbor.store import load_workspace
from harbor.viewer_workspace import lineage, proposal_reads_all, shown_proposal


def proposer_label(tree: OrgTree, proposal: Proposal) -> str:
    team_id = proposal.proposer_team_id or ROOT_SOURCE
    node = tree.nodes.get(team_id)
    return team_id if node is None else team_label(node)


async def queue_items(session: AsyncSession, user: Member, tab: QueueTab) -> list[QueueItem]:
    """Every pending proposal the reader may see on that tab, newest first, then by id."""
    # A read without the org lock: can_approve is advisory, the review route decides again.
    workspace = await load_workspace(session, ontology=False)
    visibility = await source_policy.visibility_for(session, user)
    seen = await lineage(session, visibility, user)
    tree = seen.tree or await org_store.load_tree(session)
    items: list[QueueItem] = []
    for stored in workspace.proposals:
        if stored.status != "pending":
            continue
        proposal = shown_proposal(stored, seen)
        if proposal is None:
            continue
        status = await approval.approver_status(
            session,
            user,
            approval.proposal_item(stored),
            reads_all=proposal_reads_all(stored, seen),
            tree=tree,
        )
        listed = {
            "awaiting": status.can_approve,
            "mine": stored.proposed_by.casefold() == user.id.casefold(),
            "all": True,
        }[tab]
        if not listed:
            continue
        items.append(
            QueueItem(
                kind="type_change" if proposal.action == "change_type" else "proposal",
                id=proposal.id,
                title=proposal.title,
                proposer=QueueProposer(
                    staff_id=proposal.proposed_by, team_label=proposer_label(tree, proposal)
                ),
                created_at=proposal.proposed_at or "",
                can_approve=status.can_approve,
                reason=status.reason,
            )
        )
    items.sort(key=lambda item: item.id)
    items.sort(key=lambda item: item.created_at, reverse=True)
    return items


def create_review_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/review")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.get("/queue")
    async def queue(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
        tab: QueueTab = "awaiting",
        offset: Annotated[int, Query(ge=0)] = 0,
        limit: Annotated[int, Query(ge=1, le=100)] = 50,
    ) -> ReviewQueue:
        items = await queue_items(session, user, tab)
        page = items[offset : offset + limit]
        more = offset + limit < len(items)
        return ReviewQueue(tab=tab, items=page, next_offset=offset + limit if more else None)

    return router
