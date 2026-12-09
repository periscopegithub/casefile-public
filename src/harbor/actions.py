from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from harbor.action_engine import LEGACY
from harbor.database import now
from harbor.ontology_contracts import ProposedChanges, SourceReference
from harbor.ontology_writes import ROOT_SOURCE
from harbor.property_actions import approve_property_change, prepare_property_change
from harbor.requests import ProposalRequest
from harbor.schemas import (
    AssistantOrigin,
    Proposal,
    ProposalOrigin,
    Task,
    Workspace,
    graph_entities,
)
from harbor.store import append_audit, audit


def propose(
    workspace: Workspace,
    request: ProposalRequest,
    actor: str,
    *,
    action_version: int = 1,
    changes: ProposedChanges | None = None,
    citation: SourceReference | None = None,
    origin: ProposalOrigin | AssistantOrigin | None = None,
    proposer_team_id: str | None = None,
) -> Workspace:
    for previous in workspace.proposals:
        if previous.idempotency_key == request.idempotency_key:
            stored = previous.model_dump()
            # Built-ins carry their parameters in target_id/other_id too, and proposals
            # saved before parameters existed have none.
            ignored = {
                "expected_version",
                "action_version",
                "quote",
                "type_change",
                "origin",
                "source_date",
            } | ({"parameters"} if previous.action in LEGACY else set())
            if (
                previous.proposed_by != actor
                or any(
                    stored[key] != value
                    for key, value in request.model_dump().items()
                    if key not in ignored
                )
                or request.action_version not in (None, previous.action_version)
                or request.source_date != previous.source_date
                or request.quote != (previous.citation.quote if previous.citation else None)
                or not same_type_change(request, previous)
                or not same_origin(request, previous)
            ):
                raise HTTPException(409, "Idempotency key belongs to a different request")
            return workspace
    if not 1 <= request.expected_version <= workspace.meta.version:
        raise HTTPException(409, "Workspace version is unknown; refresh before proposing")
    known = {item.id for item in workspace.evidence}
    if not set(request.evidence_ids) <= known:
        raise HTTPException(422, "Evidence reference not found")
    proposal = Proposal(
        id=str(uuid4()),
        proposed_by=actor,
        **request.model_copy(update={"expected_version": workspace.meta.version}).model_dump(
            exclude={"action_version", "quote", "type_change", "origin"}
        ),
        action_version=action_version,
        changes=changes,
        citation=citation,
        property_change=prepare_property_change(workspace, request),
        proposed_at=now().isoformat(),
        origin=origin,
        proposer_team_id=proposer_team_id,
    )
    result = workspace.model_copy(update={"proposals": [*workspace.proposals, proposal]})
    return append_audit(result, audit(actor, "action.proposed", proposal.id))


def same_origin(request: ProposalRequest, previous: Proposal) -> bool:
    """Only an assistant origin comes from the request; the server sets a trigger's."""
    asked = request.origin
    stored = previous.origin if isinstance(previous.origin, AssistantOrigin) else None
    if asked is None or stored is None:
        return asked is None and stored is None
    return (asked.conversation_id, asked.turn_id) == (stored.conversation_id, stored.turn_id)


def same_type_change(request: ProposalRequest, previous: Proposal) -> bool:
    stored = previous.changes.type_change if previous.changes else None
    asked = request.type_change
    if asked is None or stored is None:
        return asked is None and stored is None
    if (asked.subject, asked.type_kind, asked.type_id, asked.base_version, asked.reason) != (
        stored.subject,
        stored.type_kind,
        stored.type_id,
        stored.base_version,
        stored.reason,
    ):
        return False
    if stored.after is None:
        return asked.status == stored.status_after
    try:
        return type(stored.after).model_validate(asked.definition) == stored.after
    except ValidationError:
        return False


def review(workspace: Workspace, proposal_id: str, reviewer: str, *, approve: bool) -> Workspace:
    proposal = next((p for p in workspace.proposals if p.id == proposal_id), None)
    if proposal is None:
        raise HTTPException(404, "Proposal not found")
    decision = "approved" if approve else "rejected"
    if proposal.status != "pending":
        if proposal.status != decision:
            raise HTTPException(409, "Proposal has already been reviewed")
        return workspace
    tasks = list(workspace.tasks)
    merges = dict(workspace.merges)
    author = proposal.proposer_team_id or ROOT_SOURCE
    if approve:
        match proposal.action:
            case "select_property_value":
                workspace = approve_property_change(workspace, proposal)
            case "create_task":
                tasks.append(
                    Task(
                        id=proposal.id,
                        title=proposal.title,
                        assigned_to=proposal.proposed_by,
                        data_source_id=author,
                    )
                )
            case "complete_task":
                task = next((t for t in tasks if t.id == proposal.target_id), None)
                if task is None:
                    raise HTTPException(422, "Task does not exist")
                if task.status == "done":
                    raise HTTPException(409, "Task is already complete")
                tasks = [
                    t.model_copy(update={"status": "done", "version": t.version + 1})
                    if t.id == task.id
                    else t
                    for t in tasks
                ]
            case "merge_entities":
                ids = {e.id for e in graph_entities(workspace.ontology)}
                if (
                    proposal.target_id == proposal.other_id
                    or not {
                        proposal.target_id,
                        proposal.other_id,
                    }
                    <= ids
                ):
                    raise HTTPException(422, "Select two distinct entities")
                involved = set(merges) | set(merges.values())
                if {proposal.target_id, proposal.other_id} & involved:
                    raise HTTPException(409, "Unmerge existing group before merging again")
                merges[proposal.other_id] = proposal.target_id
            case "unmerge_entities":
                if proposal.target_id not in merges:
                    raise HTTPException(422, "Entity is not merged")
                del merges[proposal.target_id]
            case _:
                if proposal.changes is not None:
                    tasks.extend(
                        Task(
                            id=f"{proposal.id}-{index}",
                            title=title,
                            assigned_to=proposal.proposed_by,
                            data_source_id=author,
                        )
                        for index, title in enumerate(proposal.changes.tasks)
                    )
    updated = proposal.model_copy(
        update={
            "status": decision,
            "reviewed_by": reviewer,
            "reviewed_at": now().isoformat(),
        }
    )
    result = workspace.model_copy(
        update={
            "tasks": tasks,
            "merges": merges,
            "meta": workspace.meta.model_copy(
                update={
                    "version": workspace.meta.version + (1 if approve else 0),
                }
            ),
            "proposals": [updated if p.id == proposal.id else p for p in workspace.proposals],
        }
    )
    return append_audit(result, audit(reviewer, f"action.{decision}", proposal.id))
