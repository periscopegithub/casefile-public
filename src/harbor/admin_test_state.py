from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.admin_test_contracts import AdminTestPayload
from harbor.ai_events import EventDetail, add_event
from harbor.database import JobRow


async def stop_tests(session: AsyncSession, reason: str, keep: str | None = None) -> None:
    query = select(JobRow).where(
        JobRow.kind == "admin_test",
        JobRow.status.in_(["queued", "running"]),
    )
    if keep is not None:
        query = query.where(JobRow.id != keep)
    for job in await session.scalars(query.with_for_update()):
        finish_test(session, job, reason, status="cancelled")


def finish_test(
    session: AsyncSession,
    job: JobRow,
    error: str | None,
    *,
    status: Literal["completed", "failed", "cancelled"] = "failed",
    tokens: int | None = None,
) -> None:
    if job.status not in {"queued", "running"}:
        return
    pin = AdminTestPayload.model_validate_json(job.payload_json)
    job.status, job.error = status, error
    add_event(
        session,
        job.user_id,
        "test.passed" if status == "completed" else "test.failed",
        outcome="success" if status == "completed" else "failure",
        detail=EventDetail(
            model=pin.model,
            effort=pin.reasoning.effort,
            tokens=tokens,
            reason=None if error is None else status,
        ),
    )
