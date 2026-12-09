import logging

import anyio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

from harbor.assistant.composition import effective_assistant
from harbor.assistant.runtime import assistant_for
from harbor.assistant.seams import HOSTED_INFERENCE
from harbor.auth import Identity, require_member
from harbor.chat_records import job_context
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import Database, JobRow, lock_workspace
from harbor.dataset_parser import DatasetError
from harbor.inference import InferenceUnavailable
from harbor.investigation import investigate
from harbor.jobs import ASSISTANT_JOBS, claim_job, unexpected_failure
from harbor.ontology import OntologyError
from harbor.schemas import Run
from harbor.source_turns import retrieved_ids
from harbor.store import append_audit, audit, load_workspace, save_workspace
from harbor.summary_engine import SummaryError
from harbor.trigger_engine import evaluate_triggers
from harbor.viewer_workspace import assistant_scope

logger = logging.getLogger(__name__)


async def process_job(database: Database, settings: Settings, job: JobRow) -> None:
    if job.kind in ASSISTANT_JOBS:
        async with database.sessions.begin() as session:
            await session.execute(
                text(
                    "SELECT pg_advisory_xact_lock(hashtext(current_schema()), "
                    "hashtext('ai-execute'))"
                )
            )
            await execute_job(database, settings, job)
    else:
        await execute_job(database, settings, job)


async def execute_job(database: Database, settings: Settings, job: JobRow) -> None:
    personal = False
    try:
        if job.kind == "admin_test":
            from harbor.admin_test_worker import process_admin_test

            await process_admin_test(database, settings, job)
            return
        if job.kind == "chat" and Run.model_validate_json(job.payload_json).mode == "personal":
            from harbor.analytical_worker import process_personal

            personal = True
            await process_personal(database, settings, job)
            return
        if job.kind == "summary_preview":
            from harbor.summary_worker import process_summary_preview

            with anyio.fail_after(min(settings.job_lease_seconds - 10, 180)):
                await process_summary_preview(database, settings, job)
            return
        if job.kind == "dataset_preview":
            from harbor.dataset_worker import process_preview

            await process_preview(database, settings, job)
            return
        async with database.sessions() as session:
            await require_member(session, Identity(id=job.user_id))
            workspace = await load_workspace(session)
            if job.kind in {"investigate", "chat"}:
                workspace = await assistant_scope(session, workspace, job.user_id)
            context = await job_context(session, job) if job.kind == "chat" else None
        result: Run | None = None
        with anyio.fail_after(min(settings.job_lease_seconds - 10, 180)):
            match job.kind:
                case "investigate" | "chat":
                    async with database.sessions() as session:
                        assistant = await effective_assistant(session, settings)
                    settings = assistant.effective(settings)
                    run = Run.model_validate_json(job.payload_json)
                    if not assistant.has_mode(run.mode):
                        raise InferenceUnavailable(
                            "This assistant profile does not include the requested mode"
                        )
                    hosted = assistant.ctx.find(HOSTED_INFERENCE) if run.mode == "live" else None
                    try:
                        inference = (
                            hosted(settings, database.sessions) if hosted is not None else None
                        )
                        result = await investigate(workspace, run, inference, context)
                    except InferenceUnavailable:
                        raise
                    except Exception as exc:
                        raise InferenceUnavailable(unexpected_failure(job, exc)) from exc
                case _:
                    raise InferenceUnavailable("Unknown job type")
        async with database.sessions.begin() as session:
            if job.kind != "admin_test":
                await lock_workspace(session)
            active = await session.get(JobRow, job.id, with_for_update=True)
            if (
                active is None
                or active.status != "running"
                or active.lease_token != job.lease_token
            ):
                return
            await require_member(session, Identity(id=job.user_id))
            if job.kind == "chat":
                await job_context(session, job)
            latest = await load_workspace(session, locked=True)
            if result is not None:
                active.payload_json = result.model_dump_json()
                turn = await session.get(ChatTurnRow, job.id) if job.kind == "chat" else None
                if turn is not None:
                    turn.retrieved_evidence_ids = retrieved_ids(result)
            active.status = "completed"
            latest = append_audit(latest, audit(job.user_id, f"job.{job.kind}.completed", job.id))
            await save_workspace(session, latest)
    except (
        InferenceUnavailable,
        HTTPException,
        TimeoutError,
        ValidationError,
        OSError,
        OntologyError,
        DatasetError,
        SummaryError,
    ) as exc:
        await fail_job(database, job, exc, str(exc)[:500])
    except Exception as exc:
        if personal or job.kind not in ASSISTANT_JOBS:
            raise
        await fail_job(database, job, exc, unexpected_failure(job, exc))


async def fail_job(database: Database, job: JobRow, exc: Exception, error: str) -> None:
    logging.getLogger("harbor.worker").error(
        "job.failed", extra={"job_id": job.id, "error_type": type(exc).__name__}
    )
    async with database.sessions.begin() as session:
        if job.kind != "admin_test":
            await lock_workspace(session)
        active = await session.get(JobRow, job.id, with_for_update=True)
        if active and active.lease_token == job.lease_token and active.status == "running":
            active.status = "failed"
            active.error = error
            if active.kind == "summary_preview":
                from harbor.summary_rows import SummaryRunRow
                from harbor.summary_run_contracts import SummaryRun

                row = await session.get(SummaryRunRow, active.id)
                if row:
                    value = SummaryRun.model_validate_json(row.payload_json)
                    row.payload_json = value.model_copy(
                        update={
                            "status": "blocked",
                            "errors": (active.error,),
                        }
                    ).model_dump_json()


async def run_worker(settings: Settings, *, once: bool = False) -> None:
    settings = assistant_for(settings).effective(settings)
    database = Database(settings)
    try:
        await database.verify_schema()
        await database.initialize()
        while True:
            try:
                await evaluate_triggers(database.sessions)
            except Exception as exc:  # noqa: BLE001 -- a trigger failure must not stop jobs
                logger.warning("Trigger evaluation failed: %s", type(exc).__name__)
            job = await claim_job(database.sessions, settings)
            if job:
                await process_job(database, settings, job)
            if once:
                return
            await anyio.sleep(1)
    finally:
        await database.close()
