import re
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import httpx
import org_fixture
import pytest
from fastapi import HTTPException
from object_set_seed import user_client
from sqlalchemy import event, func, select, update
from sqlalchemy.engine import Engine
from type_change_support import shipping

from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.import_contracts import ImportBatch
from harbor.jobs import ACTIVE_REFUSALS, active_job, claim_job, refuse_active_job
from harbor.ontology_rows import ObjectRow
from harbor.worker import process_job

pytestmark = pytest.mark.anyio
_ = shipping
SEARCH = {"question": "Which shipments received more crates?", "mode": "evidence_search"}
BUSY = "An investigation is already running for you"
IMPORT_BLOCKED = "Finish or cancel active jobs before importing"
WORKSPACE_LOCK = re.compile(r"\bFROM workspace_meta\b.*\bFOR UPDATE\b")
JOB_LOCK = re.compile(r"\bFROM jobs\b.*\bFOR UPDATE\b")


@pytest.fixture
async def investigator(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, "investigator") as other:
        yield other


async def start(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post("/api/runs", json=SEARCH)


async def add_jobs(settings: Settings, *jobs: JobRow) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            session.add_all(jobs)
    finally:
        await database.close()


async def set_status(settings: Settings, job_id: str, status: str) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await session.execute(update(JobRow).where(JobRow.id == job_id).values(status=status))
    finally:
        await database.close()


async def status_of(database: Database, job_id: str) -> str:
    async with database.sessions() as session:
        job = await session.get(JobRow, job_id)
        assert job is not None
        return job.status


@contextmanager
def recorded() -> Iterator[list[str]]:
    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(" ".join(str(args[2]).split()))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(Engine, "before_cursor_execute", record)


def first_lock(statements: list[str], pattern: re.Pattern[str]) -> int:
    found = [i for i, sql in enumerate(statements) if pattern.search(sql)]
    assert found, f"No statement takes the lock {pattern.pattern}"
    return found[0]


async def test_a_second_investigation_by_the_same_user_is_refused(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given an evidence search the developer has queued
    first = await start(client)
    assert first.status_code == 202, first.text

    # When they start another one
    second = await start(client)

    # Then it is refused, and only the first job exists
    assert second.status_code == 409, second.text
    assert second.json() == {"detail": BUSY}
    database = Database(settings)
    try:
        async with database.sessions() as session:
            jobs = list(
                await session.scalars(select(JobRow.id).where(JobRow.kind == "investigate"))
            )
    finally:
        await database.close()
    assert jobs == [first.json()["id"]]


async def test_another_users_investigation_is_accepted(
    shipping: None, client: httpx.AsyncClient, investigator: httpx.AsyncClient
) -> None:
    # Given an evidence search the developer has queued
    mine = await start(client)
    assert mine.status_code == 202, mine.text

    # When the investigator starts one, and then a second
    theirs = await start(investigator)
    again = await start(investigator)

    # Then their first is accepted beside the developer's, and their second is refused
    assert theirs.status_code == 202, theirs.text
    assert theirs.json()["status"] == "queued"
    assert again.status_code == 409, again.text
    assert again.json()["detail"] == BUSY


async def test_only_queued_and_running_investigations_count(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    database = Database(settings)
    try:
        # Given a queued search that the worker has claimed, so it is running
        queued = await start(client)
        assert queued.status_code == 202, queued.text
        claimed = await claim_job(database.sessions, settings)
        assert claimed is not None and claimed.id == queued.json()["id"]
        refused = await start(client)
        assert refused.status_code == 409, refused.text

        # When the worker completes it, a new search is accepted
        await process_job(database, settings, claimed)
        assert await status_of(database, claimed.id) == "completed"
        following = await start(client)
        assert following.status_code == 202, following.text

        # And once that one is cancelled, another is accepted too
        cancelled = await client.post(f"/api/runs/{following.json()['id']}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        assert cancelled.json()["status"] == "cancelled"
        last = await start(client)
        assert last.status_code == 202, last.text
    finally:
        await database.close()


async def test_active_job_scopes_investigations_by_user_and_imports_by_everything(
    settings: Settings,
) -> None:
    # Given a queued investigation by ada, a completed one by bob and a queued chat turn by bob
    await add_jobs(
        settings,
        JobRow(id="ada-search", user_id="ada", kind="investigate", status="queued"),
        JobRow(id="bob-search", user_id="bob", kind="investigate", status="completed"),
        JobRow(id="bob-chat", user_id="bob", kind="chat", status="queued"),
    )
    database = Database(settings)
    try:
        async with database.sessions() as session:
            # When each scope is asked for its active job
            ada = await active_job(session, "investigate", "ada")
            bob = await active_job(session, "investigate", "bob")
            busy = await active_job(session, "import", "")
            with pytest.raises(HTTPException) as refused:
                await refuse_active_job(session, "investigate", "ada")
            with pytest.raises(HTTPException) as blocked:
                await refuse_active_job(session, "import", "")
            await refuse_active_job(session, "investigate", "bob")

        # Then only ada's own search counts for her, nothing for bob, and anything for an import
        assert (ada, bob) == ("ada-search", None)
        assert busy in {"ada-search", "bob-chat"}
        assert (refused.value.status_code, refused.value.detail) == (409, BUSY)
        assert (blocked.value.status_code, blocked.value.detail) == (409, IMPORT_BLOCKED)
        assert ACTIVE_REFUSALS["import"] == IMPORT_BLOCKED

        # And once only an administrator's connection test is active, an import may run
        await set_status(settings, "ada-search", "failed")
        await set_status(settings, "bob-chat", "cancelled")
        await add_jobs(
            settings,
            JobRow(id="admin-check", user_id="ada", kind="admin_test", status="running"),
        )
        async with database.sessions() as session:
            assert await active_job(session, "import", "") is None
            await refuse_active_job(session, "import", "")
    finally:
        await database.close()


async def test_an_import_waits_for_every_other_active_job(
    client: httpx.AsyncClient, settings: Settings, approver: dict[str, str]
) -> None:
    # Given the seed sources, readable by the root and the Approvers Team
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.register_seed_sources(session)
    finally:
        await database.close()

    # And an import staged into the empty workspace and someone's queued investigation
    preview = await client.post("/api/imports/preview")
    assert preview.status_code == 200, preview.text
    batch = ImportBatch.model_validate(preview.json())
    decision = {
        "expected_version": batch.expected_version,
        "source_sha256": batch.source_sha256,
        "acknowledged": True,
    }
    await add_jobs(
        settings, JobRow(id="queued-search", user_id="ada", kind="investigate", status="queued")
    )

    # When an approver approves it
    refused = await client.post(f"/api/imports/{batch.id}/approve", json=decision, headers=approver)

    # Then it is refused and the graph stays empty
    assert refused.status_code == 409, refused.text
    assert refused.json() == {"detail": IMPORT_BLOCKED}
    database = Database(settings)
    try:
        async with database.sessions() as session:
            assert await session.scalar(select(func.count()).select_from(ObjectRow)) == 0
    finally:
        await database.close()

    # And once the search is cancelled, an active connection test does not stop the import
    await set_status(settings, "queued-search", "cancelled")
    await add_jobs(
        settings, JobRow(id="admin-check", user_id="ada", kind="admin_test", status="queued")
    )
    approved = await client.post(
        f"/api/imports/{batch.id}/approve", json=decision, headers=approver
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


async def test_the_worker_locks_the_workspace_before_the_job_row_it_completes(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a claimed evidence search
    queued = await start(client)
    assert queued.status_code == 202, queued.text
    database = Database(settings)
    try:
        claimed = await claim_job(database.sessions, settings)
        assert claimed is not None

        # When the worker completes it
        with recorded() as statements:
            await process_job(database, settings, claimed)

        # Then it took the workspace row before the job row, as every workspace writer does
        assert await status_of(database, claimed.id) == "completed"
        assert first_lock(statements, WORKSPACE_LOCK) < first_lock(statements, JOB_LOCK)
    finally:
        await database.close()


async def test_the_worker_locks_the_workspace_before_the_job_row_it_fails(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a claimed evidence search whose user then loses their Team
    queued = await start(client)
    assert queued.status_code == 202, queued.text
    database = Database(settings)
    try:
        claimed = await claim_job(database.sessions, settings)
        assert claimed is not None
        async with database.sessions.begin() as session:
            await org_fixture.revoke_member(session, "local-developer")

        # When the worker processes it
        with recorded() as statements:
            await process_job(database, settings, claimed)

        # Then the job fails, and its failure took the workspace row before the job row
        assert await status_of(database, claimed.id) == "failed"
        assert first_lock(statements, WORKSPACE_LOCK) < first_lock(statements, JOB_LOCK)
    finally:
        await database.close()


async def test_a_claim_locks_the_workspace_only_to_fail_lapsed_jobs(
    shipping: None, settings: Settings
) -> None:
    # Given a shared job whose lease lapsed after its last attempt
    await add_jobs(
        settings,
        JobRow(
            id="lapsed-preview",
            user_id="local-developer",
            kind="dataset_preview",
            status="running",
            lease_until=now() - timedelta(hours=1),
            attempts=settings.job_max_attempts,
        ),
    )
    database = Database(settings)
    try:
        # When the worker claims, it fails that job after taking the workspace row first
        with recorded() as lapsed:
            assert await claim_job(database.sessions, settings) is None
        assert await status_of(database, "lapsed-preview") == "failed"
        assert first_lock(lapsed, WORKSPACE_LOCK) < first_lock(lapsed, JOB_LOCK)

        # And a claim with nothing lapsed takes no workspace lock
        await add_jobs(
            settings,
            JobRow(id="queued-search", user_id="local-developer", kind="investigate"),
        )
        with recorded() as plain:
            claimed = await claim_job(database.sessions, settings)
        assert claimed is not None and claimed.id == "queued-search"
        assert not any(WORKSPACE_LOCK.search(sql) for sql in plain)
    finally:
        await database.close()
