from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.database import JobRow
from harbor.schemas import Run, Workspace
from harbor.store import load_workspace


async def workspace_with_runs(session: AsyncSession) -> Workspace:
    value = await load_workspace(session)
    jobs = await session.scalars(
        select(JobRow)
        .where(JobRow.kind == "investigate")
        .order_by(JobRow.created_at.desc())
        .limit(20)
    )
    runs = [
        Run.model_validate_json(j.payload_json).model_copy(
            update={
                "status": j.status,
                "error": j.error,
                "attempts": j.attempts,
            }
        )
        for j in jobs
    ]
    return value.model_copy(update={"runs": runs, "audit": value.audit[-100:]})
