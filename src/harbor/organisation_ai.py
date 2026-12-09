from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Final, assert_never

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.ai_events import AdminEventRow, EventDetail, EventDraft, add_event
from harbor.analytical_contracts import AnalyticalTrace
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.analytical_state import cancel_trace
from harbor.database import Database, JobRow, now
from harbor.schemas import Contract
from harbor.store import append_audit, audit, load_workspace, save_workspace

STOP_REASONS: Final = {
    "plugins": (
        "Stopped: the AI administrator changed the assistant plugins. "
        "Ask again; no automatic retry."
    ),
    "model": "Stopped: the AI administrator changed the model. Ask again; no automatic retry.",
    "effort": (
        "Stopped: the AI administrator changed the thinking effort. Ask again; no automatic retry."
    ),
    "test": (
        "Stopped: the AI administrator is testing the connection. Ask again; no automatic retry."
    ),
    "disconnect": (
        "Stopped: the AI administrator disconnected Organisation AI. Ask again once it is "
        "reconnected; no automatic retry."
    ),
    "reconnect": (
        "Stopped: the AI administrator reconnected Organisation AI. Ask again; no automatic retry."
    ),
}


def pause_reason(code: str) -> str:
    return (
        f"Stopped: Organisation AI is paused ({code}). Ask again after the AI administrator "
        "tests it; no automatic retry."
    )


def active_questions() -> Select[tuple[JobRow]]:
    return select(JobRow).where(
        JobRow.status.in_(["queued", "running"]),
        JobRow.id.in_(select(AnalyticalTraceRow.run_id)),
    )


class PersonUsage(Contract):
    user_id: str
    questions: dict[str, int]
    model_requests: int
    tokens: int
    tests: int


class UsageReport(Contract):
    today: list[PersonUsage]
    last_7_days: list[PersonUsage]


async def stop_questions(
    database: Database | AsyncSession,
    reason: str,
    actor: str,
    *,
    code: str,
    keep: str | None = None,
    event: EventDraft | None = None,
) -> int:
    from harbor.admin_test_state import stop_tests

    match database:
        case Database():
            async with database.sessions.begin() as session:
                return await stop_questions(
                    session, reason, actor, code=code, keep=keep, event=event
                )
        case AsyncSession():
            session = database
        case unreachable:
            assert_never(unreachable)
    await stop_tests(session, reason, keep)
    query = active_questions() if keep is None else active_questions().where(JobRow.id != keep)
    jobs = list(await session.scalars(query.with_for_update()))
    for job in jobs:
        job.status = "cancelled"
        job.error = reason
        await cancel_trace(session, job)
    if jobs:
        workspace = await load_workspace(session, locked=True)
        for job in jobs:
            workspace = append_audit(workspace, audit(actor, "ai.turn_stopped", job.id))
        await save_workspace(session, workspace)
    if event is not None:
        add_event(session, actor, event.action, outcome=event.outcome, detail=event.detail)
    if jobs:
        add_event(
            session,
            actor,
            "turns.stopped",
            detail=EventDetail(reason=code, count=len(jobs)),
        )
    return len(jobs)


async def question_counts(database: Database) -> tuple[int, int]:
    async with database.sessions() as session:
        rows = await session.execute(
            select(JobRow.status, func.count())
            .where(JobRow.id.in_(active_questions().with_only_columns(JobRow.id)))
            .group_by(JobRow.status)
        )
        counts = {status: count for status, count in rows.tuples()}
    return counts.get("queued", 0), counts.get("running", 0)


@dataclass
class Tally:
    questions: dict[str, int] = field(default_factory=dict)
    model_requests: int = 0
    tokens: int = 0
    tests: int = 0


async def usage_report(database: Database) -> UsageReport:
    today = now().replace(hour=0, minute=0, second=0, microsecond=0)
    since = today - timedelta(days=6)
    async with database.sessions() as session:
        questions = (
            (
                await session.execute(
                    select(JobRow.created_at, AnalyticalTraceRow.payload_json)
                    .join(AnalyticalTraceRow, AnalyticalTraceRow.run_id == JobRow.id)
                    .where(JobRow.created_at >= since)
                )
            )
            .tuples()
            .all()
        )
        tests = (
            (
                await session.execute(
                    select(
                        AdminEventRow.created_at, AdminEventRow.actor, AdminEventRow.detail_json
                    ).where(
                        AdminEventRow.action.in_(["test.passed", "test.failed"]),
                        AdminEventRow.created_at >= since,
                    )
                )
            )
            .tuples()
            .all()
        )

    def window(start: datetime) -> list[PersonUsage]:
        people: dict[str, Tally] = {}
        for created, payload in questions:
            if created >= start:
                trace = AnalyticalTrace.model_validate_json(payload)
                tally = people.setdefault(trace.user_id, Tally())
                tally.questions[trace.outcome] = tally.questions.get(trace.outcome, 0) + 1
                tally.model_requests += trace.dispatches
                tally.tokens += sum(usage.total_tokens for usage in trace.usage)
        for created, actor, detail_json in tests:
            if created >= start:
                detail = EventDetail.model_validate_json(detail_json)
                tally = people.setdefault(actor, Tally())
                tally.tests += 1
                tally.model_requests += detail.reason != "allowance_exhausted"
                tally.tokens += detail.tokens or 0
        return [
            PersonUsage(user_id=user_id, **asdict(tally))
            for user_id, tally in sorted(people.items())
        ]

    return UsageReport(today=window(today), last_7_days=window(since))
