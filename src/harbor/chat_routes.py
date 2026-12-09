from collections.abc import AsyncIterator
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval, source_policy, view_context
from harbor.analytical_contracts import AnalyticalContext, AnalyticalTrace
from harbor.analytical_state import cancel_trace, read_trace
from harbor.assistant.composition import effective_assistant, switch_lock
from harbor.auth import Identity, Member, identify, require_member
from harbor.chat_contracts import (
    ChatTurn,
    Conversation,
    ConversationDetail,
    CreateConversation,
    SendTurn,
)
from harbor.chat_records import (
    checked_source,
    conversation_contract,
    conversation_turns,
    owned_conversation,
    run_contract,
    source_sequence,
    turn_allowed,
    turn_contract,
)
from harbor.chat_rows import ChatTurnRow, ConversationRow
from harbor.config import Settings
from harbor.conversation_search import ConversationQuery, search_conversations
from harbor.conversation_search_contracts import ConversationSearchResult
from harbor.database import Database, JobRow, now
from harbor.jobs import refuse_active_job
from harbor.model_connection import ModelConnection
from harbor.personal_auth_types import PersonalAuthError
from harbor.personal_chat import queue_trace, validate_context
from harbor.personal_gate import require_ai_member, require_ai_transport, require_personal_enabled
from harbor.personal_reasoning import ReasoningConfiguration
from harbor.personal_routes import auth_failure
from harbor.schemas import Run, graph_entities
from harbor.source_turns import trace_allowed, trace_objects_visible, turn_lineage
from harbor.store import append_audit, audit, load_workspace, save_workspace
from harbor.viewer_workspace import assistant_scope


def create_chat_router(
    database: Database,
    settings: Settings,
    connection: ModelConnection,
) -> APIRouter:
    router = APIRouter(prefix="/api/conversations")

    async def signed_identity(request: Request) -> Identity:
        # A dependency, so FastAPI runs it once per request. The Organisation AI gates compare
        # the signed identity (pre-production: the Supabase subject); every stored id is the
        # Member's staff id.
        return await identify(request, settings)

    async def identity(signed: Annotated[Identity, Depends(signed_identity)]) -> Member:
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.get("")
    async def conversations(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[Conversation]:
        rows = await session.scalars(
            select(ConversationRow)
            .where(ConversationRow.user_id == user.id)
            .order_by(ConversationRow.updated_at.desc())
            .limit(100)
        )
        return [conversation_contract(row) for row in rows]

    @router.post("", status_code=201)
    async def create(
        payload: CreateConversation,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Conversation:
        approval.require_proposer(user)
        value = await load_workspace(session, locked=True)
        count = await session.scalar(
            select(func.count())
            .select_from(ConversationRow)
            .where(ConversationRow.user_id == user.id)
        )
        if count is not None and count >= 100:
            raise HTTPException(409, "You have 100 conversations; delete one to start another")
        timestamp = now()
        row = ConversationRow(
            id=str(uuid4()),
            user_id=user.id,
            title=payload.title.strip() or "New conversation",
            created_at=timestamp,
            updated_at=timestamp,
        )
        session.add(row)
        await save_workspace(
            session, append_audit(value, audit(user.id, "conversation.created", row.id))
        )
        return conversation_contract(row)

    @router.get("/search")
    async def search(
        request: Request,
        user: Annotated[Member, Depends(identity)],
        signed: Annotated[Identity, Depends(signed_identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
        q: Annotated[str, Query(max_length=200)] = "",
    ) -> list[ConversationSearchResult]:

        def authorize_personal() -> None:
            require_ai_transport(request, settings)
            require_ai_member(settings, signed)

        return await search_conversations(
            session, ConversationQuery(user.id, q.strip()), authorize_personal
        )

    @router.get("/{conversation_id}")
    async def detail(
        request: Request,
        conversation_id: str,
        user: Annotated[Member, Depends(identity)],
        signed: Annotated[Identity, Depends(signed_identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ConversationDetail:
        conversation = await owned_conversation(session, conversation_id, user.id)
        workspace = await assistant_scope(session, await load_workspace(session), user.id)
        visibility = await source_policy.visibility_for(session, user)
        turns, last_sequence = await conversation_turns(
            session, conversation, workspace, visibility
        )
        if any(isinstance(turn, ChatTurn) and turn.run.mode == "personal" for turn in turns):
            require_ai_transport(request, settings)
            require_ai_member(settings, signed)
        return ConversationDetail(
            conversation=conversation_contract(conversation),
            turns=turns,
            last_sequence=last_sequence,
        )

    @router.post("/{conversation_id}/turns", status_code=202)
    async def send(
        request: Request,
        conversation_id: str,
        payload: SendTurn,
        user: Annotated[Member, Depends(identity)],
        signed: Annotated[Identity, Depends(signed_identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ChatTurn:
        approval.require_proposer(user)
        if payload.view is not None:
            view_context.require_size(payload.view)
        context = (
            payload.analytical_context or AnalyticalContext()
            if payload.mode == "personal"
            else None
        )
        if payload.mode == "personal":
            require_ai_transport(request, settings)
            require_ai_member(settings, signed)
        elif payload.analytical_context is not None:
            raise HTTPException(422, "Published analytical context requires Organisation AI mode")
        await switch_lock(session)
        assistant = await effective_assistant(session, settings)
        workspace = await load_workspace(session, locked=True)
        member = await require_member(session, user, lock=True)
        seen = await assistant_scope(session, workspace, user.id)
        conversation = await owned_conversation(session, conversation_id, user.id)
        existing = await session.scalar(
            select(ChatTurnRow).where(
                ChatTurnRow.conversation_id == conversation_id,
                ChatTurnRow.request_id == str(payload.request_id),
            )
        )
        if existing:
            job = await session.get(JobRow, existing.id)
            if job is None or job.user_id != user.id or job.kind != "chat":
                raise HTTPException(409, "Conversation job is unavailable")
            run = Run.model_validate_json(job.payload_json)
            if (
                run.question != payload.question
                or run.mode != payload.mode
                or existing.selected_ids != payload.selected_ids
                or run.analytical_context != context
            ):
                raise HTTPException(409, "Request ID was already used for a different question")
            visibility = await source_policy.visibility_for(session, member)
            lineage = await turn_lineage(session, visibility)
            if not await turn_allowed(session, lineage, existing, run):
                raise HTTPException(404, "Conversation turn not found")
            if (
                existing.source_turn_id != payload.source_turn_id
                or existing.source_relation != payload.source_relation
            ):
                raise HTTPException(409, "Request ID was already used for a different question")
            shown = await source_sequence(session, conversation, existing, lineage)
            return turn_contract(existing, job, seen, shown)
        source = await checked_source(session, conversation, member, payload, context)
        allowed = {e.id for e in graph_entities(seen.ontology)}
        if not set(payload.selected_ids) <= allowed:
            raise HTTPException(404, "Selected object not found")
        if not seen.evidence:
            raise HTTPException(409, "Import synthetic evidence first")
        if not assistant.has_mode(payload.mode):
            raise HTTPException(409, "This assistant profile does not include the selected mode")
        if payload.mode == "live" and not settings.ai_available:
            raise HTTPException(503, "Live AI is not configured; use labeled evidence search")
        personal_model = ""
        generation = ""
        reasoning: ReasoningConfiguration | None = None
        if payload.mode == "personal":
            require_personal_enabled(settings)
            try:
                status = await connection.status()
            except PersonalAuthError as exc:
                raise auth_failure(exc) from None
            if not status.ready or not status.model:
                raise HTTPException(
                    409,
                    "Organisation AI is not ready; your AI administrator must connect and test it",
                )
            personal_model, generation = status.model, status.generation
            reasoning = ReasoningConfiguration.for_effort(status.effort)
            await validate_context(session, settings, member, seen, context or AnalyticalContext())
        resolved = (
            await view_context.resolve(session, member, payload.view)
            if payload.view is not None
            else None
        )
        asked = view_context.asked_from(resolved) if resolved is not None else None
        seen_ids = resolved.ids if resolved is not None else None
        view_ids = sorted(seen_ids.objects | seen_ids.links) if seen_ids is not None else []
        last = await session.scalar(
            select(func.max(ChatTurnRow.sequence)).where(
                ChatTurnRow.conversation_id == conversation_id
            )
        )
        sequence = (last or 0) + 1
        if sequence > 100:
            raise HTTPException(409, "Conversation limit reached; start a new conversation")
        await refuse_active_job(session, "chat", conversation_id)
        timestamp = now()
        run = Run(
            id=str(uuid4()),
            question=payload.question,
            mode=payload.mode,
            status="queued",
            created_at=timestamp.isoformat(),
            prompt_version=assistant.prompt_version
            if payload.mode == "personal"
            else "chat-investigator-v1",
            model=personal_model or (settings.active_model if payload.mode == "live" else "none"),
            analytical_context=context,
            reasoning=reasoning,
            # The worker's gate compares this subject; pinned only when it is not the staff id.
            signed_id=signed.id if payload.mode == "personal" and signed.id != user.id else None,
        )
        job = JobRow(
            id=run.id,
            user_id=user.id,
            kind="chat",
            status="queued",
            payload_json=run.model_dump_json(),
            attempts=0,
            error=None,
        )
        turn = ChatTurnRow(
            id=run.id,
            conversation_id=conversation_id,
            sequence=sequence,
            request_id=str(payload.request_id),
            selected_ids=payload.selected_ids,
            source_turn_id=payload.source_turn_id,
            source_relation=payload.source_relation,
            asked_from=asked.model_dump() if asked is not None else None,
            view_ids=view_ids or None,
        )
        session.add_all([job, turn])
        if payload.mode == "personal":
            view = resolved.view if resolved is not None else None
            await queue_trace(session, run, user.id, generation, view=view)
        conversation.updated_at = timestamp
        await save_workspace(
            session, append_audit(workspace, audit(user.id, "chat.queued", run.id))
        )
        return turn_contract(turn, job, seen, source_sequence=source.sequence if source else None)

    @router.post("/{conversation_id}/turns/{turn_id}/cancel")
    async def cancel(
        request: Request,
        conversation_id: str,
        turn_id: str,
        user: Annotated[Member, Depends(identity)],
        signed: Annotated[Identity, Depends(signed_identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> ChatTurn:
        approval.require_proposer(user)
        conversation = await owned_conversation(session, conversation_id, user.id)
        turn = await session.get(ChatTurnRow, turn_id)
        job = await session.get(JobRow, turn_id, with_for_update=True)
        if (
            turn is None
            or turn.conversation_id != conversation_id
            or job is None
            or job.user_id != user.id
            or job.kind != "chat"
        ):
            raise HTTPException(404, "Conversation turn not found")
        workspace = await load_workspace(session, locked=True)
        member = await require_member(session, user, lock=True)
        run = run_contract(job)
        visibility = await source_policy.visibility_for(session, member)
        lineage = await turn_lineage(session, visibility)
        hidden = not await turn_allowed(session, lineage, turn, run)
        if run.mode == "personal":
            try:
                require_ai_transport(request, settings)
                require_ai_member(settings, signed)
            except HTTPException:
                # A hidden turn answers as an unknown one, whatever the gate says (D-15).
                if hidden:
                    raise HTTPException(404, "Conversation turn not found") from None
                raise
        if job.status in {"queued", "running"}:
            job.status = "cancelled"
            await cancel_trace(session, job)
            await save_workspace(
                session, append_audit(workspace, audit(user.id, "chat.cancelled", job.id))
            )
        if hidden:
            # Raising rolls back; commit first so a hidden job cannot keep its conversation busy.
            await session.commit()
            raise HTTPException(404, "Conversation turn not found")
        shown = await source_sequence(session, conversation, turn, lineage)
        scope = await assistant_scope(session, workspace, user.id)
        return turn_contract(turn, job, scope, shown)

    @router.get("/{conversation_id}/turns/{turn_id}/trace")
    async def trace(
        request: Request,
        conversation_id: str,
        turn_id: str,
        user: Annotated[Member, Depends(identity)],
        signed: Annotated[Identity, Depends(signed_identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> AnalyticalTrace:
        require_ai_transport(request, settings)
        require_ai_member(settings, signed)
        await owned_conversation(session, conversation_id, user.id)
        turn = await session.get(ChatTurnRow, turn_id)
        job = await session.get(JobRow, turn_id)
        if (
            turn is None
            or job is None
            or turn.conversation_id != conversation_id
            or job.user_id != user.id
        ):
            raise HTTPException(404, "Conversation turn not found")
        run = run_contract(job)
        if run.mode != "personal":
            raise HTTPException(404, "Conversation turn not found")
        visibility = await source_policy.visibility_for(session, user)
        seen = await turn_lineage(session, visibility)
        if not await turn_allowed(session, seen, turn, run):
            raise HTTPException(404, "Conversation turn not found")
        recorded = await read_trace(session, job)
        if seen is not None and not trace_allowed(seen, recorded):
            raise HTTPException(404, "Conversation turn not found")
        if seen is not None and not await trace_objects_visible(session, visibility, recorded):
            raise HTTPException(404, "Conversation turn not found")
        return recorded

    return router
