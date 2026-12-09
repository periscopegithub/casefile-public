import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final, Literal, assert_never

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import Select, cast, func, select
from sqlalchemy.dialects.postgresql import JSONB, JSONPATH
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.auth import Identity
from harbor.chat_contracts import Conversation
from harbor.chat_records import conversation_contract, run_contract
from harbor.chat_rows import ChatTurnRow, ConversationRow
from harbor.conversation_search_contracts import ConversationSearchResult, SearchStatus
from harbor.database import JobRow
from harbor.schemas import Contract
from harbor.source_policy import visibility_for
from harbor.source_turns import traced_objects, turn_lineage, viewed

MAX_CONVERSATIONS: Final = 100
MAX_TURNS: Final = 100
MAX_SNIPPET: Final = 240
CITATION_MARKER: Final = re.compile(r"\[\[[^\[\]]+\]\]")
STATUS: Final = TypeAdapter(SearchStatus)


class SearchTurn(Contract):
    id: str
    question: str
    mode: Literal["live", "evidence_search", "personal"]
    status: SearchStatus
    evidence_text: tuple[str, ...]
    personal_text: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ConversationHistory:
    conversation: Conversation
    turns: tuple[SearchTurn, ...]


@dataclass(frozen=True, slots=True)
class ConversationQuery:
    user_id: str
    text: str


async def search_conversations(
    session: AsyncSession, query: ConversationQuery, authorize_personal: Callable[[], None]
) -> list[ConversationSearchResult]:
    rows = await session.scalars(
        select(ConversationRow)
        .where(ConversationRow.user_id == query.user_id)
        .order_by(ConversationRow.updated_at.desc())
        .limit(MAX_CONVERSATIONS)
    )
    conversations = {row.id: conversation_contract(row) for row in rows}
    if not conversations:
        return []
    statement = (
        select(ChatTurnRow.conversation_id, JobRow)
        .join(JobRow, JobRow.id == ChatTurnRow.id)
        .where(
            ChatTurnRow.conversation_id.in_(conversations),
            JobRow.user_id == query.user_id,
            JobRow.kind == "chat",
        )
    )
    hidden = await hidden_turns(session, query, statement)
    visible = statement.where(ChatTurnRow.id.not_in(hidden)) if hidden else statement
    status_rows = await session.execute(
        visible.with_only_columns(ChatTurnRow.conversation_id, JobRow.status)
        .distinct(ChatTurnRow.conversation_id)
        .order_by(ChatTurnRow.conversation_id, ChatTurnRow.sequence.desc())
    )
    latest = {identifier: STATUS.validate_python(status) for identifier, status in status_rows}
    matches = {
        identifier: match
        for identifier, conversation in conversations.items()
        if (match := match_conversation(ConversationHistory(conversation, ()), query.text))
        is not None
    }
    if query.text:
        payload = cast(JobRow.payload_json, JSONB)
        projection = func.jsonb_build_object(
            "id",
            JobRow.id,
            "question",
            payload["question"],
            "mode",
            payload["mode"],
            "status",
            JobRow.status,
            "evidence_text",
            func.jsonb_path_query_array(payload, cast("$.result.summary", JSONPATH))
            .op("||")(
                func.jsonb_path_query_array(
                    payload, cast("$.result.findings[*].statement", JSONPATH)
                )
            )
            .op("||")(
                func.jsonb_path_query_array(payload, cast("$.result.alternatives[*]", JSONPATH))
            )
            .op("||")(func.jsonb_path_query_array(payload, cast("$.result.gaps[*]", JSONPATH)))
            .op("||")(
                func.jsonb_path_query_array(payload, cast("$.result.next_steps[*]", JSONPATH))
            ),
            "personal_text",
            func.jsonb_path_query_array(
                payload, cast("$.analytical_result.interpretation", JSONPATH)
            )
            .op("||")(
                func.jsonb_path_query_array(
                    payload, cast("$.analytical_result.claims[*].interpretation", JSONPATH)
                )
            )
            .op("||")(
                func.jsonb_path_query_array(
                    payload, cast("$.analytical_result.limitations[*]", JSONPATH)
                )
            ),
        )
        jobs = await session.stream(
            statement.with_only_columns(ChatTurnRow.conversation_id, projection)
            .order_by(ChatTurnRow.sequence.desc())
            .limit(MAX_CONVERSATIONS * MAX_TURNS)
            .execution_options(yield_per=200)
        )
        personal_checked = False
        skipped_turns = 0
        try:
            async for identifier, projected in jobs.tuples():
                if projected["mode"] == "personal" and not personal_checked:
                    authorize_personal()
                    personal_checked = True
                if projected["id"] in hidden:
                    continue
                try:
                    run = SearchTurn.model_validate(projected)
                except ValidationError:
                    skipped_turns += 1
                    continue
                if identifier in matches:
                    continue
                match = match_conversation(
                    ConversationHistory(conversations[identifier], (run,)), query.text
                )
                if match is not None:
                    matches[identifier] = match
        finally:
            await jobs.close()
            if skipped_turns:
                logging.getLogger("harbor.conversation_search").warning(
                    "conversation_search.malformed_turns_skipped",
                    extra={"skipped_turns": skipped_turns},
                )
    return [
        matches[identifier].model_copy(update={"status": latest.get(identifier)})
        for identifier in conversations
        if identifier in matches
    ]


def matching_snippet(text: str, query: str) -> str | None:
    if not query:
        return text[:MAX_SNIPPET]
    match = re.search(re.escape(query), text, re.IGNORECASE)
    if match is None:
        return None
    if len(text) <= MAX_SNIPPET:
        return text
    context = max(0, (MAX_SNIPPET - len(match.group()) - 2) // 2)
    start = max(0, match.start() - context)
    end = start + MAX_SNIPPET - 2
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def answer_text(run: SearchTurn) -> tuple[str, ...]:
    if run.status != "completed":
        return ()
    match run.mode:
        case "personal":
            return tuple(CITATION_MARKER.sub("", text) for text in run.personal_text)
        case "evidence_search" | "live":
            return run.evidence_text
        case unreachable:
            assert_never(unreachable)


def match_conversation(history: ConversationHistory, query: str) -> ConversationSearchResult | None:
    status = history.turns[0].status if history.turns else None
    title = matching_snippet(history.conversation.title, query)
    if title is not None:
        return ConversationSearchResult(
            conversation=history.conversation,
            snippet=title,
            matched_field="title",
            status=status,
        )
    for run in history.turns:
        question = matching_snippet(run.question, query)
        if question is not None:
            return ConversationSearchResult(
                conversation=history.conversation,
                snippet=question,
                matched_field="question",
                turn_id=run.id,
                status=status,
            )
        for text in answer_text(run):
            answer = matching_snippet(text, query)
            if answer is not None:
                return ConversationSearchResult(
                    conversation=history.conversation,
                    snippet=answer,
                    matched_field="answer",
                    turn_id=run.id,
                    status=status,
                )
    return None


async def hidden_turns(
    session: AsyncSession, query: ConversationQuery, statement: Select[Any]
) -> set[str]:
    """Turns that refer to a record the searcher can't see."""
    visibility = await visibility_for(session, Identity(id=query.user_id))
    seen = await turn_lineage(session, visibility)
    if seen is None:
        return set()
    rows = await session.execute(
        statement.with_only_columns(
            JobRow,
            ChatTurnRow.retrieved_evidence_ids,
            ChatTurnRow.selected_ids,
            ChatTurnRow.view_ids,
        )
    )
    turns = [
        (job.id, run_contract(job), retrieved, selected, view_ids)
        for job, retrieved, selected, view_ids in rows
    ]
    traced = await traced_objects(session, [i for i, run, *_ in turns if run.mode == "personal"])
    return {
        i
        for i, run, retrieved, selected, view_ids in turns
        if not seen.allows(run, retrieved, selected, viewed(traced, i, view_ids))
    }
