from typing import Final

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.analytical_contracts import AnalyticalContext
from harbor.auth import Identity
from harbor.chat_context import ConversationContext
from harbor.chat_contracts import (
    ChatObject,
    ChatTurn,
    Conversation,
    HiddenTurn,
    SendTurn,
    TurnSource,
)
from harbor.chat_failures import classify_failure
from harbor.chat_rows import ChatTurnRow, ConversationRow
from harbor.database import JobRow
from harbor.schemas import Run, Workspace, graph_entities
from harbor.source_policy import Visibility, visibility_for
from harbor.source_turns import TurnLineage, traced_objects, turn_lineage, viewed
from harbor.view_contracts import AskedFrom

SOURCE_STEPS: Final = 100


def conversation_contract(row: ConversationRow) -> Conversation:
    return Conversation(
        id=row.id,
        title=row.title,
        created_at=row.created_at.isoformat(),
        updated_at=row.updated_at.isoformat(),
    )


async def owned_conversation(
    session: AsyncSession,
    conversation_id: str,
    user_id: str,
) -> ConversationRow:
    row = await session.get(ConversationRow, conversation_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(404, "Conversation not found")
    return row


def run_contract(job: JobRow) -> Run:
    # The pinned subject stays in the job; clients never see it.
    return Run.model_validate_json(job.payload_json).model_copy(
        update={
            "status": job.status,
            "error": job.error,
            "attempts": job.attempts,
            "signed_id": None,
        }
    )


def turn_contract(
    row: ChatTurnRow,
    job: JobRow,
    workspace: Workspace,
    source_sequence: int | None = None,
) -> ChatTurn:
    run = run_contract(job)
    cited = (
        {c.evidence_id for f in run.result.findings for c in f.citations} if run.result else set()
    )
    related = {e for source in workspace.evidence if source.id in cited for e in source.entity_ids}
    objects = graph_entities(workspace.ontology)
    entities = {e.id: e for e in objects}
    return ChatTurn(
        id=row.id,
        sequence=row.sequence,
        run=run,
        selected_objects=[
            ChatObject(id=e.id, name=e.name)
            for e in (entities.get(i) for i in row.selected_ids)
            if e is not None
        ],
        related_objects=[ChatObject(id=e.id, name=e.name) for e in objects if e.id in related][:8],
        failure_code=classify_failure(job.status, job.error),
        source=TurnSource(
            relation=row.source_relation, turn_id=row.source_turn_id, sequence=source_sequence
        )
        if row.source_turn_id is not None and row.source_relation is not None
        else None,
        asked_from=AskedFrom.model_validate(row.asked_from) if row.asked_from is not None else None,
    )


async def owned_turn(
    session: AsyncSession, conversation: ConversationRow, turn_id: str
) -> tuple[ChatTurnRow, JobRow] | None:
    """A chat turn of this conversation that its owner asked; None for any other id."""
    row = await session.get(ChatTurnRow, turn_id)
    job = await session.get(JobRow, turn_id)
    if (
        row is None
        or job is None
        or row.conversation_id != conversation.id
        or job.user_id != conversation.user_id
        or job.kind != "chat"
    ):
        return None
    return row, job


async def turn_allowed(
    session: AsyncSession, seen: TurnLineage | None, row: ChatTurnRow, run: Run
) -> bool:
    """Whether the reader may see this stored turn: always, while she reads every source."""
    if seen is None:
        return True
    traced = (await traced_objects(session, [row.id])) if run.mode == "personal" else {}
    return seen.allows(
        run, row.retrieved_evidence_ids, row.selected_ids, viewed(traced, row.id, row.view_ids)
    )


async def checked_source(
    session: AsyncSession,
    conversation: ConversationRow,
    user: Identity,
    payload: SendTurn,
    context: AnalyticalContext | None,
) -> ChatTurnRow | None:
    """The visible, finished turn a new question edits or reruns; a rerun repeats it exactly."""
    if payload.source_turn_id is None:
        return None
    found = await owned_turn(session, conversation, payload.source_turn_id)
    if found is None:
        raise HTTPException(404, "Conversation turn not found")
    row, job = found
    run = run_contract(job)
    visibility = await visibility_for(session, user)
    if not await turn_allowed(session, await turn_lineage(session, visibility), row, run):
        raise HTTPException(404, "Conversation turn not found")
    if job.status in {"queued", "running"}:
        raise HTTPException(409, "Wait for that turn to finish")
    if payload.source_relation == "regenerate" and (
        run.question != payload.question
        or run.mode != payload.mode
        or row.selected_ids != payload.selected_ids
        or run.analytical_context != context
    ):
        raise HTTPException(422, "This turn can't run again unchanged; use Edit question instead")
    return row


async def source_sequence(
    session: AsyncSession,
    conversation: ConversationRow,
    row: ChatTurnRow,
    seen: TurnLineage | None,
) -> int | None:
    """The sequence of the turn this one edits or reruns, while the reader can see that turn."""
    if row.source_turn_id is None:
        return None
    found = await owned_turn(session, conversation, row.source_turn_id)
    if found is None:
        return None
    source, job = found
    if not await turn_allowed(session, seen, source, run_contract(job)):
        return None
    return source.sequence


async def conversation_turns(
    session: AsyncSession,
    conversation: ConversationRow,
    workspace: Workspace,
    visibility: Visibility,
) -> tuple[list[ChatTurn | HiddenTurn], int]:
    """Every turn in sequence order, a hidden one as its notice, and the last sequence."""
    seen = await turn_lineage(session, visibility)
    rows = await session.execute(
        select(ChatTurnRow, JobRow)
        .join(JobRow, JobRow.id == ChatTurnRow.id)
        .where(
            ChatTurnRow.conversation_id == conversation.id,
            JobRow.user_id == conversation.user_id,
            JobRow.kind == "chat",
        )
        .order_by(ChatTurnRow.sequence)
        .limit(100)
    )
    found = [(row, job, run_contract(job)) for row, job in rows.tuples()]
    traced = (
        await traced_objects(session, [row.id for row, _, run in found if run.mode == "personal"])
        if seen is not None
        else {}
    )
    visible = {
        row.id
        for row, _, run in found
        if seen is None
        or seen.allows(
            run, row.retrieved_evidence_ids, row.selected_ids, viewed(traced, row.id, row.view_ids)
        )
    }
    # A source shows its sequence only while it is one of the turns the reader sees.
    shown = {row.id: row.sequence for row, _, _ in found if row.id in visible}
    return (
        [
            turn_contract(
                row,
                job,
                workspace,
                shown.get(row.source_turn_id) if row.source_turn_id else None,
            )
            if row.id in visible
            else HiddenTurn(id=row.id, sequence=row.sequence)
            for row, job, _ in found
        ],
        max((row.sequence for row, _, _ in found), default=0),
    )


async def source_chain(session: AsyncSession, row: ChatTurnRow) -> list[str]:
    """The turns this one stands in for: its source, that turn's source, and so on.

    The walk stays in the conversation and ends at a missing turn, a cycle, or SOURCE_STEPS.
    """
    if row.source_turn_id is None:
        return []
    found = await session.execute(
        select(ChatTurnRow.id, ChatTurnRow.source_turn_id).where(
            ChatTurnRow.conversation_id == row.conversation_id
        )
    )
    links = {turn: source for turn, source in found.tuples()}
    chain: list[str] = []
    turn = row.source_turn_id
    while turn is not None and turn in links and turn not in chain and len(chain) < SOURCE_STEPS:
        chain.append(turn)
        turn = links[turn]
    return chain


async def job_context(session: AsyncSession, job: JobRow, limit: int = 6) -> ConversationContext:
    row = await session.get(ChatTurnRow, job.id)
    if row is None:
        raise HTTPException(404, "Conversation turn not found")
    await owned_conversation(session, row.conversation_id, job.user_id)
    # An edit or rerun replaces the turns it comes from, so the model sees none of them.
    chain = await source_chain(session, row)
    history = await session.execute(
        select(
            JobRow,
            ChatTurnRow.retrieved_evidence_ids,
            ChatTurnRow.selected_ids,
            ChatTurnRow.view_ids,
        )
        .join(ChatTurnRow, ChatTurnRow.id == JobRow.id)
        .where(
            ChatTurnRow.conversation_id == row.conversation_id,
            ChatTurnRow.sequence < row.sequence,
            ChatTurnRow.id.not_in(chain),
            JobRow.user_id == job.user_id,
            JobRow.kind == "chat",
            JobRow.status == "completed",
        )
        .order_by(ChatTurnRow.sequence.desc())
        .limit(limit)
    )
    visibility = await visibility_for(session, Identity(id=job.user_id))
    seen = await turn_lineage(session, visibility)
    runs = [
        (previous.id, run_contract(previous), retrieved, selected, view_ids)
        for previous, retrieved, selected, view_ids in history.tuples()
    ]
    traced = (
        await traced_objects(session, [i for i, run, *_ in runs if run.mode == "personal"])
        if seen is not None
        else {}
    )
    return ConversationContext(
        selected_ids=row.selected_ids,
        history=list(
            reversed(
                [
                    run
                    for i, run, retrieved, selected, view_ids in runs
                    if seen is None
                    or seen.allows(run, retrieved, selected, viewed(traced, i, view_ids))
                ]
            )
        ),
    )
