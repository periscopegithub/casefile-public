from typing import Literal

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import object_sets, source_policy
from harbor.analytical_contracts import AnalyticalTrace
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.auth import Identity, require_member
from harbor.chat_records import job_context
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.inference import InferenceUnavailable
from harbor.ontology_contracts import OntologySnapshot
from harbor.personal_gate import require_ai_member, require_personal_enabled
from harbor.schemas import Run, Workspace
from harbor.store import append_audit, audit, load_workspace, save_workspace
from harbor.viewer_workspace import assistant_scope


async def read_trace(session: AsyncSession, job: JobRow) -> AnalyticalTrace:
    row = await session.get(AnalyticalTraceRow, job.id)
    if row is None or row.user_id != job.user_id:
        raise InferenceUnavailable("Private analytical trace is unavailable")
    trace = AnalyticalTrace.model_validate_json(row.payload_json)
    run = Run.model_validate_json(job.payload_json)
    if (trace.run_id, trace.user_id, trace.model, trace.context) != (
        job.id,
        job.user_id,
        run.model,
        run.analytical_context,
    ):
        raise InferenceUnavailable("Private analytical trace integrity mismatch")
    return trace


async def authorized_workspace(
    session: AsyncSession,
    settings: Settings,
    job: JobRow,
) -> Workspace:
    require_personal_enabled(settings)
    identity = Identity(id=job.user_id)
    # The gate compares the subject the turn was asked as (pre-production: the Supabase
    # subject); jobs that pin none, and every local one, compare the staff id as before.
    signed = Run.model_validate_json(job.payload_json).signed_id
    require_ai_member(settings, Identity(id=signed or job.user_id))
    current = await session.get(JobRow, job.id, populate_existing=True)
    if current is None or current.status != "running" or current.lease_token != job.lease_token:
        raise InferenceUnavailable("Personal analytical turn is no longer active")
    member = await require_member(session, identity)
    context = await job_context(session, job)
    workspace = await load_workspace(session, ontology=False)
    visibility = await source_policy.visibility_for(session, member)
    wanted = list(dict.fromkeys(context.selected_ids))
    selected = await object_sets.get_objects(session, visibility, wanted)
    # The snapshot carries only the selected objects, for ConversationContext.prepare.
    snapshot = OntologySnapshot(
        object_types=[], link_types=[], objects=selected, assertions=[], links=[]
    )
    return (await assistant_scope(session, workspace, job.user_id)).model_copy(
        update={"ontology": snapshot}
    )


async def save_progress(database: Database, job: JobRow, trace: AnalyticalTrace) -> None:
    async with database.sessions.begin() as session:
        active = await session.get(JobRow, job.id, with_for_update=True)
        if active is None or active.status != "running" or active.lease_token != job.lease_token:
            raise InferenceUnavailable("Personal analytical turn is no longer active")
        row = await session.get(AnalyticalTraceRow, job.id)
        if row is None:
            raise InferenceUnavailable("Private analytical trace is unavailable")
        row.payload_json = trace.model_dump_json()


async def record_retrieval(database: Database, job: JobRow, evidence_ids: list[str]) -> None:
    """Add the evidence a tool returned to the turn's retrieval lineage, uncapped."""
    if not evidence_ids:
        return
    async with database.sessions.begin() as session:
        turn = await session.get(ChatTurnRow, job.id, with_for_update=True)
        if turn is not None:
            turn.retrieved_evidence_ids = list(
                dict.fromkeys([*(turn.retrieved_evidence_ids or ()), *evidence_ids])
            )


async def finish_personal(
    database: Database,
    settings: Settings,
    job: JobRow,
    trace: AnalyticalTrace,
    result: Run | None,
    error: str | None,
) -> None:
    async with database.sessions.begin() as session:
        active = await session.get(JobRow, job.id, with_for_update=True)
        if active is None or active.lease_token != job.lease_token:
            return
        outcome: Literal["completed", "failed", "cancelled"] = (
            "cancelled" if active.status == "cancelled" else "failed"
        )
        if active.status == "running" and result is not None:
            try:
                await authorized_workspace(session, settings, job)
            except (HTTPException, InferenceUnavailable):
                error = "Access was revoked before completion"
            else:
                active.payload_json = result.model_dump_json()
                outcome = "completed"
        if active.status not in {"running", "cancelled"}:
            return
        active.status = outcome
        active.error = (
            error if outcome == "failed" else active.error if outcome == "cancelled" else None
        )
        row = await session.get(AnalyticalTraceRow, job.id)
        if row is not None:
            row.payload_json = trace.model_copy(update={"outcome": outcome}).model_dump_json()
        workspace = await load_workspace(session, locked=True)
        await save_workspace(
            session,
            append_audit(
                workspace,
                audit(job.user_id, f"personal_chat.{outcome}", job.id),
            ),
        )


async def cancel_trace(session: AsyncSession, job: JobRow) -> None:
    row = await session.get(AnalyticalTraceRow, job.id)
    if row is not None:
        trace = AnalyticalTrace.model_validate_json(row.payload_json)
        row.payload_json = trace.model_copy(update={"outcome": "cancelled"}).model_dump_json()
