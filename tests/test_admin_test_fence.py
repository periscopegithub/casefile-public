from collections.abc import Awaitable, Callable
from datetime import timedelta

import httpx
import pytest
from admin_test_support import AdminHarness
from sqlalchemy import event
from sqlalchemy.orm import Session
from test_objects import seed
from test_personal_workflow import enqueue

from harbor.admin_test_connection import release_readiness
from harbor.admin_test_contracts import AdminTestPayload
from harbor.admin_test_worker import TestExecution as Execution
from harbor.database import JobRow, now
from harbor.jobs import claim_job
from harbor.main import create_app
from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import SavedState
from harbor.worker import process_job

pytest_plugins = ["admin_test_support"]
pytestmark = pytest.mark.anyio


class SimulatedCrash(BaseException):
    """Bypass ordinary worker exception compensation at a durable-write boundary."""


async def test_crash_after_credential_save_cannot_publish_readiness(
    admin_harness: AdminHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = admin_harness
    queued = await harness.enqueue()
    claimed = await harness.claim()
    pin = AdminTestPayload.model_validate_json(claimed.payload_json)
    original_save = harness.env.manager.repository.save

    async def crash_after_save(state: SavedState) -> None:
        await original_save(state)
        if state.tested_model is not None:
            raise SimulatedCrash

    with monkeypatch.context() as crash:
        crash.setattr(harness.env.manager.repository, "save", crash_after_save)
        execution = Execution(harness.database, harness.settings, claimed, pin, harness.env.manager)
        with pytest.raises(SimulatedCrash):
            await execution.run()

    restarted = PersonalConnection(
        harness.settings.data_dir, "owner", store=harness.env.store, http=harness.env.http
    )
    assert not (await restarted.status()).ready
    async with harness.database.sessions.begin() as session:
        active = await session.get(JobRow, queued.id)
        assert active and active.status == "running"
        active.lease_until = now() - timedelta(seconds=1)
    assert await claim_job(harness.database.sessions, harness.settings) is None
    assert (await harness.status(queued.id)).status == "failed"
    assert harness.dispatches() == 1
    assert not (await restarted.status()).ready
    await harness.enqueue()
    await harness.run()
    assert (await restarted.status()).ready
    assert harness.dispatches() == 2


async def test_readiness_remains_blocked_until_database_commit(
    admin_harness: AdminHarness,
) -> None:
    harness = admin_harness
    await harness.enqueue()
    ready_at_commit: list[bool] = []

    def observe_commit(session: Session) -> None:
        if any(isinstance(row, JobRow) and row.status == "completed" for row in session.dirty):
            saved = SavedState.model_validate_json(next(iter(harness.env.store.values.values())))
            ready_at_commit.append(harness.env.manager._status(saved).ready)

    event.listen(Session, "before_commit", observe_commit)
    try:
        await harness.run()
    finally:
        event.remove(Session, "before_commit", observe_commit)
    assert ready_at_commit == [False]
    assert (await harness.env.manager.status()).ready


async def test_crash_after_database_commit_leaves_fence_for_explicit_retest(
    admin_harness: AdminHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = admin_harness
    queued = await harness.enqueue()
    claimed = await harness.claim()
    pin = AdminTestPayload.model_validate_json(claimed.payload_json)

    async def crash_before_release(
        connection: PersonalConnection,
        pin: AdminTestPayload,
        operation_id: str,
        *,
        guard: Callable[[], Awaitable[None]],
    ) -> None:
        raise SimulatedCrash

    with monkeypatch.context() as crash:
        crash.setattr("harbor.admin_test_worker.release_readiness", crash_before_release)
        execution = Execution(harness.database, harness.settings, claimed, pin, harness.env.manager)
        with pytest.raises(SimulatedCrash):
            await execution.run()
    assert (await harness.status(queued.id)).status == "completed"
    assert not (await harness.env.manager.status()).ready
    assert await claim_job(harness.database.sessions, harness.settings) is None
    assert harness.dispatches() == 1
    await harness.enqueue()
    await harness.run()
    assert (await harness.env.manager.status()).ready
    assert harness.dispatches() == 2


@pytest.mark.parametrize("changed", ["generation", "readiness_operation"])
async def test_old_completion_cannot_clear_superseding_fence(
    admin_harness: AdminHarness, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    harness = admin_harness
    await harness.enqueue()

    async def supersede(
        connection: PersonalConnection,
        pin: AdminTestPayload,
        operation_id: str,
        *,
        guard: Callable[[], Awaitable[None]],
    ) -> None:
        async with connection.repository.locked():
            state = await connection.repository.load()
            await connection.repository.save(state.model_copy(update={changed: "new-operation"}))
        await release_readiness(connection, pin, operation_id, guard=guard)

    monkeypatch.setattr("harbor.admin_test_worker.release_readiness", supersede)
    await harness.run()
    assert not (await harness.env.manager.status()).ready
    assert (await harness.env.manager.repository.load()).readiness_operation is not None


async def test_personal_worker_blocks_dispatch_while_readiness_is_fenced(
    admin_harness: AdminHarness,
) -> None:
    harness = admin_harness
    await harness.env.manager.test()
    app = create_app(harness.settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url="http://127.0.0.1:8123",
            headers=harness.client.headers,
        ) as client:
            await seed(client, harness.settings)
            _, run_id, _ = await enqueue(client)
    claimed = await harness.claim()
    assert claimed.id == run_id
    async with harness.env.manager.repository.locked():
        state = await harness.env.manager.repository.load()
        await harness.env.manager.repository.save(
            state.model_copy(update={"readiness_operation": "uncommitted-test"})
        )
    before = harness.dispatches()
    await process_job(harness.database, harness.settings, claimed)
    async with harness.database.sessions() as session:
        active = await session.get(JobRow, run_id)
        assert active and active.status == "failed"
        assert active.error in {
            "Organisation AI connection or model changed; no automatic retry",
            "Organisation AI connection or access changed; the turn was stopped",
        }
    assert harness.dispatches() == before
