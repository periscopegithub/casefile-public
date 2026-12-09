import httpx
import pytest
from sqlalchemy import select

from harbor.config import Settings
from harbor.database import Database, JobRow


@pytest.mark.anyio
async def test_administrator_job_is_marked_by_its_kind_and_stays_out_of_shared_jobs(
    settings: Settings, client: httpx.AsyncClient
) -> None:
    # Given an administrator job, which has no scope or case column to mark it
    columns = JobRow.__table__.columns.keys()
    assert "scope" not in columns and not any("case" in column for column in columns)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            session.add(
                JobRow(
                    id="admin-operation",
                    user_id="local-developer",
                    kind="admin_test",
                    payload_json="{}",
                )
            )
        # When it is read back
        async with database.sessions() as session:
            row = await session.scalar(select(JobRow).where(JobRow.id == "admin-operation"))
            # Then its kind alone marks it as an administrator job
            assert row is not None and row.kind == "admin_test"
    finally:
        await database.close()
    # And the shared job list leaves it out
    jobs = await client.get("/api/jobs")
    assert jobs.status_code == 200, jobs.text
    assert "admin-operation" not in [job["id"] for job in jobs.json()]
