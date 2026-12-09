from collections.abc import AsyncIterator
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import action_store, approval, source_policy
from harbor.action_access import action_access
from harbor.action_engine import persist_changes
from harbor.actions import review
from harbor.api_contracts import JobInfo, SessionInfo, SessionTeam, SessionUser
from harbor.auth import Member, identify, require_member
from harbor.brief import MarkdownResponse, render_brief
from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.evidence_response import downloadable, evidence_response
from harbor.jobs import refuse_active_job
from harbor.ontology_store import load_ontology_slice
from harbor.ontology_writes import ROOT_SOURCE
from harbor.org_rules import team_label
from harbor.property_actions import persist_property_change
from harbor.proposal_service import submit_proposal
from harbor.requests import NoteRequest, ProposalRequest, ReviewRequest, RunRequest
from harbor.retrieval import search
from harbor.run_records import workspace_with_runs
from harbor.schemas import Evidence, Note, Proposal, Run
from harbor.source_policy import project_evidence, visible_evidence_ids
from harbor.store import append_audit, audit, load_workspace, save_workspace
from harbor.type_migration import require_current_base, type_label
from harbor.viewer_workspace import (
    OWNER_ONLY_JOBS,
    lineage,
    own_impact,
    project,
    proposal_reads_all,
    proposal_visible,
    visible_jobs,
)


def create_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    async def session_provider() -> AsyncIterator[AsyncSession]:
        async with database.sessions.begin() as session:
            yield session

    @router.get("/session")
    async def session_info(
        request: Request, session: Annotated[AsyncSession, Depends(session_provider)]
    ) -> SessionInfo:
        signed = await identify(request, settings)
        member = await require_member(session, signed, needs_team=False)
        team = member.team
        return SessionInfo(
            user=SessionUser(
                staff_id=member.staff_id,
                display_name=member.display_name,
                is_admin=member.is_admin,
            ),
            team=None
            if team is None
            else SessionTeam(id=team.id, label=team_label(team), function=team.function),
            # The raw signed id, exactly as the AI gates compare it; AI routes need a Team (A17).
            ai_admin=team is not None
            and (settings.auth_mode == "development" or settings.preproduction_enabled)
            and signed.id in settings.ai_administrators,
        )

    @router.get("/workspace")
    async def workspace(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Response:
        visibility = await source_policy.visibility_for(session, user)
        value = await workspace_with_runs(session)
        seen = await project(session, value, visibility, user)
        return JSONResponse(seen.model_dump(mode="json"))

    @router.get("/search")
    async def search_evidence(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
        q: str = "",
    ) -> list[Evidence]:
        visibility = await source_policy.visibility_for(session, user)
        found = await search(session, q[:2000], visibility.readable)
        return await project_evidence(session, visibility, found)

    @router.get("/evidence/{evidence_id}/download")
    async def download(
        evidence_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Response:
        visibility = await source_policy.visibility_for(session, user)
        item = await downloadable(session, visibility, evidence_id)
        return evidence_response(item, settings)

    @router.get("/jobs")
    async def jobs(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> list[JobInfo]:
        visibility = await source_policy.visibility_for(session, user)
        shown: list[JobRow] = []
        offset = 0
        while len(shown) < 20:
            page = list(
                await session.scalars(
                    select(JobRow)
                    .where(JobRow.kind.not_in(OWNER_ONLY_JOBS))
                    .order_by(JobRow.created_at.desc(), JobRow.id.desc())
                    .offset(offset)
                    .limit(200)
                )
            )
            shown += await visible_jobs(session, visibility, page)
            if len(page) < 200:
                break
            offset += 200
        return [JobInfo(id=j.id, status=j.status, kind=j.kind, error=j.error) for j in shown[:20]]

    @router.post("/runs", status_code=202)
    async def start_run(
        payload: RunRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Run:
        approval.require_proposer(user)
        value = await load_workspace(session, locked=True)
        member = await require_member(session, user, lock=True)
        visibility = await source_policy.visibility_for(session, member)
        if not await visible_evidence_ids(session, visibility):
            raise HTTPException(409, "Import synthetic evidence first")
        if payload.mode == "live" and not settings.ai_available:
            raise HTTPException(503, "Live AI is not configured; use labeled evidence search")
        await refuse_active_job(session, "investigate", user.id)
        run = Run(
            id=str(uuid4()),
            question=payload.question,
            status="queued",
            mode=payload.mode,
            created_at=now().isoformat(),
            model=settings.active_model if payload.mode == "live" else "none",
        )
        session.add(
            JobRow(
                id=run.id,
                user_id=user.id,
                kind="investigate",
                payload_json=run.model_dump_json(),
                status="queued",
            )
        )
        await save_workspace(session, append_audit(value, audit(user.id, "run.queued", run.id)))
        return run

    @router.post("/runs/{run_id}/cancel")
    async def cancel(
        run_id: str,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> JobInfo:
        approval.require_proposer(user)
        job = await session.get(JobRow, run_id, with_for_update=True)
        if job is None or job.kind in {"chat", "summary_preview", "admin_test"}:
            raise HTTPException(404, "Run not found")
        # A job follows the subject it works on, so a hidden one is an unknown id (D-8, D7)
        visibility = await source_policy.visibility_for(session, user)
        if not await visible_jobs(session, visibility, [job]):
            raise HTTPException(404, "Run not found")
        if job.status in {"queued", "running"}:
            job.status = "cancelled"
            value = await load_workspace(session, locked=True, ontology=False)
            await save_workspace(
                session, append_audit(value, audit(user.id, "job.cancelled", job.id))
            )
        return JobInfo(id=job.id, status=job.status, kind=job.kind)

    @router.post("/notes")
    async def add_note(
        payload: NoteRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Note:
        member = approval.require_proposer(user)
        value = await load_workspace(session, locked=True, ontology=False)
        note = Note(
            id=str(uuid4()),
            body=payload.body,
            author=member.id,
            created_at=now().isoformat(),
            data_source_id=member.team.id if member.team else ROOT_SOURCE,
        )
        value = value.model_copy(update={"notes": [*value.notes, note]})
        await save_workspace(session, append_audit(value, audit(user.id, "note.created", note.id)))
        return note

    @router.post("/proposals")
    async def proposal(
        payload: ProposalRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Proposal:
        return await submit_proposal(session, user=user, request=payload)

    @router.post("/proposals/{proposal_id}/review")
    async def review_proposal(
        proposal_id: str,
        payload: ReviewRequest,
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> Proposal:
        workspace, member = await action_access(session, user)
        target = next((p for p in workspace.proposals if p.id == proposal_id), None)
        visibility = await source_policy.visibility_for(session, member)
        seen = await lineage(session, visibility, member)
        shown = target is not None and proposal_visible(target, seen)
        reads_all = target is not None and proposal_reads_all(target, seen)
        item = None if target is None else approval.proposal_item(target)
        await approval.require_capable(session, member, item, shown=shown)
        if target is None or item is None:
            raise HTTPException(404, "Proposal not found")
        definition = await action_store.stored_version(
            session, target.action, target.action_version
        )
        if definition is None:
            raise HTTPException(409, "The proposal's action type version is missing")
        status = await approval.approver_status(session, member, item, reads_all=reads_all)
        if not status.can_approve:
            # A proposal D11 hides stays unknown; one D11 shows hears why (D-2).
            if not shown:
                raise HTTPException(404, "Proposal not found")
            raise HTTPException(403, status.reason)
        approve = payload.decision == "approved"
        change = target.changes.type_change if target.changes else None
        if change is not None and target.status == "pending":
            if approve:
                await require_current_base(session, change)
            workspace = append_audit(
                workspace,
                audit(member.id, f"type.{payload.decision}", type_label(change)),
            )
        workspace = await load_ontology_slice(
            session, workspace, [target.target_id, target.other_id], (), visibility
        )
        value = review(workspace, proposal_id, member.id, approve=approve)
        await save_workspace(session, value)
        await persist_property_change(session, workspace, value, proposal_id, member.id)
        await persist_changes(session, workspace, value, proposal_id, member.id)
        return own_impact(next(p for p in value.proposals if p.id == proposal_id), member.id)

    @router.get("/brief", response_class=MarkdownResponse)
    async def brief(
        user: Annotated[Member, Depends(identity)],
        session: Annotated[AsyncSession, Depends(session_provider)],
    ) -> str:
        visibility = await source_policy.visibility_for(session, user)
        value = await workspace_with_runs(session)
        return render_brief(await project(session, value, visibility, user))

    return router
