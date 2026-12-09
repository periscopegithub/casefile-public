import logging
import sysconfig
from collections.abc import Mapping
from datetime import timedelta
from types import MappingProxyType
from typing import Final, Literal
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import or_, select, text, true
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.analytical_contracts import AnalyticalTrace
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import JobRow, SessionFactory, lock_workspace, now
from harbor.dataset_rows import DatasetRevisionRow
from harbor.schemas import Run
from harbor.summary_rows import SummaryRunRow

ASSISTANT_JOBS: Final = frozenset({"chat", "investigate", "admin_test"})
LIBRARY_PATHS: Final = tuple(
    {sysconfig.get_paths()[name] for name in ("stdlib", "platstdlib", "purelib", "platlib")}
)
ActiveKind = Literal["chat", "investigate", "summary_preview", "dataset_preview", "import"]
ACTIVE: Final = ("queued", "running")
ACTIVE_REFUSALS: Final[Mapping[ActiveKind, str]] = MappingProxyType(
    {
        "chat": "This conversation already has a running turn",
        "investigate": "An investigation is already running for you",
        "summary_preview": "A preview is already running for this summary",
        "dataset_preview": "A preview is already running for this dataset",
        "import": "Finish or cancel active jobs before importing",
    }
)


def searches_evidence(job: JobRow) -> bool:
    try:
        return Run.model_validate_json(job.payload_json).mode == "evidence_search"
    except ValidationError:
        return False


async def active_job(session: AsyncSession, kind: ActiveKind, scope_key: str) -> str | None:
    query = select(JobRow.id).where(JobRow.status.in_(ACTIVE))
    match kind:
        case "chat":
            query = query.join(ChatTurnRow, ChatTurnRow.id == JobRow.id).where(
                JobRow.kind == "chat", ChatTurnRow.conversation_id == scope_key
            )
        case "investigate":
            query = query.where(JobRow.kind == "investigate", JobRow.user_id == scope_key)
        case "summary_preview":
            query = query.join(SummaryRunRow, SummaryRunRow.id == JobRow.id).where(
                JobRow.kind == "summary_preview", SummaryRunRow.summary_id == scope_key
            )
        case "dataset_preview":
            query = query.join(DatasetRevisionRow, DatasetRevisionRow.id == JobRow.id).where(
                JobRow.kind == "dataset_preview", DatasetRevisionRow.dataset_id == scope_key
            )
        case "import":
            query = query.where(JobRow.kind != "admin_test")
    return await session.scalar(query.limit(1))


async def refuse_active_job(session: AsyncSession, kind: ActiveKind, scope_key: str) -> None:
    if await active_job(session, kind, scope_key) is not None:
        raise HTTPException(409, ACTIVE_REFUSALS[kind])


async def claim_job(sessions: SessionFactory, settings: Settings) -> JobRow | None:
    async with sessions.begin() as session:
        from harbor.admin_test_contracts import AdminTestPayload
        from harbor.admin_test_state import finish_test

        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(current_schema()), hashtext('ai-claim'))")
        )
        cutoff = now()
        lapsed = [
            JobRow.status == "running",
            JobRow.lease_until < cutoff,
            JobRow.attempts >= settings.job_max_attempts,
        ]
        # Their failures join the change feed, which locks the workspace, so it goes first.
        if await session.scalar(
            select(JobRow.id).where(*lapsed, JobRow.kind != "admin_test").limit(1)
        ):
            await lock_workspace(session)
        recoverable: list[str] = []
        stopped = await session.execute(
            select(JobRow, AnalyticalTraceRow)
            .outerjoin(AnalyticalTraceRow, AnalyticalTraceRow.run_id == JobRow.id)
            .where(
                JobRow.status == "running",
                JobRow.lease_until < cutoff,
                JobRow.kind.in_(ASSISTANT_JOBS),
            )
            .with_for_update(skip_locked=True, of=JobRow)
        )
        for job, row in stopped.tuples():
            if job.kind == "admin_test":
                finish_test(session, job, "Connection test interrupted; no automatic retry")
            elif row is not None:
                job.status = "failed"
                job.error = (
                    "Organisation AI was interrupted; no automatic retry. "
                    "Submit a new turn explicitly."
                )
                trace = AnalyticalTrace.model_validate_json(row.payload_json)
                row.payload_json = trace.model_copy(
                    update={"outcome": "interrupted"}
                ).model_dump_json()
            elif searches_evidence(job):
                recoverable.append(job.id)
            else:
                job.status = "failed"
                job.error = (
                    "Live AI was interrupted; no automatic retry. Submit a new turn explicitly."
                )
        await session.flush()
        expired = select(JobRow).where(*lapsed).with_for_update(skip_locked=True)
        for job in await session.scalars(expired):
            job.status = "failed"
            job.error = "Worker lease expired; retry limit reached"
            if job.kind == "summary_preview":
                from harbor.summary_run_contracts import SummaryRun

                row = await session.get(SummaryRunRow, job.id)
                if row:
                    value = SummaryRun.model_validate_json(row.payload_json)
                    row.payload_json = value.model_copy(
                        update={
                            "status": "failed",
                            "errors": (job.error,),
                        }
                    ).model_dump_json()
        lane_busy = await session.scalar(
            select(JobRow.id)
            .where(
                JobRow.kind.in_(ASSISTANT_JOBS),
                JobRow.status == "running",
                JobRow.lease_until >= cutoff,
            )
            .limit(1)
        )
        query = (
            select(JobRow)
            .where(
                or_(
                    JobRow.status == "queued",
                    (JobRow.status == "running")
                    & (JobRow.lease_until < cutoff)
                    & (JobRow.kind.not_in(ASSISTANT_JOBS) | JobRow.id.in_(recoverable)),
                ),
                JobRow.attempts < settings.job_max_attempts,
                JobRow.kind.not_in(ASSISTANT_JOBS) if lane_busy else true(),
            )
            .order_by(JobRow.created_at)
            .limit(1)
        )
        job = (await session.scalars(query.with_for_update(skip_locked=True))).one_or_none()
        if job is None:
            return None
        # A claim holds the job row without the workspace row, so it stays out of the change feed.
        await session.execute(text("SELECT set_config('harbor.jobs_quiet', 'on', true)"))
        job.status = "running"
        job.attempts += 1
        job.lease_token = str(uuid4())
        lease_seconds = settings.job_lease_seconds
        if job.kind == "admin_test":
            pin = AdminTestPayload.model_validate_json(job.payload_json)
            budget = pin.reasoning.time_budget_seconds
            lease_seconds = max(lease_seconds, budget + 60)
            job.payload_json = pin.model_copy(
                update={
                    "deadline": cutoff + timedelta(seconds=budget),
                }
            ).model_dump_json()
        personal = await session.get(AnalyticalTraceRow, job.id)
        if personal is not None:
            trace = AnalyticalTrace.model_validate_json(personal.payload_json)
            budget = trace.reasoning.time_budget_seconds if trace.reasoning else 120
            lease_seconds = max(lease_seconds, budget + 60)
        job.lease_until = cutoff + timedelta(seconds=lease_seconds)
        return job


def unexpected_failure(job: JobRow, error: BaseException) -> str:
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    frames: list[str] = []
    tb = error.__traceback__
    while tb is not None:
        module, code = str(tb.tb_frame.f_globals.get("__name__", "?")), tb.tb_frame.f_code
        if module.split(".")[0] == "harbor" or not code.co_filename.startswith(LIBRARY_PATHS):
            frames.append(f"{module}.{code.co_qualname}:{tb.tb_lineno}")
        tb = tb.tb_next
    kind, where = type(error).__name__, " via ".join(reversed(frames[-3:])) or "unknown"
    logging.getLogger("harbor.worker").error(
        "assistant.unexpected_error job=%s error=%s at %s",
        job.id,
        kind,
        where,
        extra={"job_id": job.id, "error_type": kind, "location": where},
    )
    return f"Unexpected assistant error ({kind}); no automatic retry"
