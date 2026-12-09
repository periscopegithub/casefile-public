from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any, Final

import anyio
import httpx
import pytest
from admin_test_support import AdminHarness

from harbor import admin_test_worker, org_store
from harbor.admin_test_contracts import AdminTestPayload
from harbor.database import JobRow, now
from harbor.jobs import claim_job
from harbor.personal_auth_http import PersonalHTTP
from harbor.personal_auth_types import RESOURCE
from harbor.personal_reasoning import ReasoningConfiguration
from harbor.worker import process_job

pytest_plugins = ["admin_test_support"]
pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("change", ["role", "generation", "model", "profile", "effort"])
async def test_pinned_inputs_rechecked_before_dispatch(
    admin_harness: AdminHarness,
    change: str,
) -> None:
    harness = admin_harness
    job = await harness.enqueue()
    if change == "role":
        harness.settings.ai_admin_ids = "other-admin"
    elif change == "generation":
        await harness.env.manager.disconnect()
    elif change == "model":
        await harness.env.manager.select_model("model-b")
    else:
        async with harness.database.sessions.begin() as session:
            row = await session.get(JobRow, job.id)
            assert row
            pin = AdminTestPayload.model_validate_json(row.payload_json)
            updates = (
                {"assistant_fingerprint": "changed"}
                if change == "profile"
                else {"reasoning": ReasoningConfiguration.for_effort("high")}
            )
            row.payload_json = pin.model_copy(update=updates).model_dump_json()
    await harness.run()
    async with harness.database.sessions() as session:
        row = await session.get(JobRow, job.id)
        assert row and row.status == "failed"
    assert harness.dispatches() == 0
    assert not (await harness.env.manager.status()).ready


async def test_high_effort_lease_and_expired_worker_never_replay(
    admin_harness: AdminHarness,
) -> None:
    harness = admin_harness
    job = await harness.enqueue()
    async with harness.database.sessions.begin() as session:
        row = await session.get(JobRow, job.id)
        assert row
        pin = AdminTestPayload.model_validate_json(row.payload_json)
        row.payload_json = pin.model_copy(
            update={
                "reasoning": ReasoningConfiguration.for_effort("high"),
            }
        ).model_dump_json()
    before = now()
    claimed = await harness.claim()
    assert claimed.lease_until and claimed.lease_until >= before + timedelta(seconds=360)
    pin = AdminTestPayload.model_validate_json(claimed.payload_json)
    assert pin.deadline and pin.deadline >= before + timedelta(seconds=300)
    async with harness.database.sessions.begin() as session:
        row = await session.get(JobRow, job.id)
        assert row
        row.lease_until = now() - timedelta(seconds=1)
    assert await claim_job(harness.database.sessions, harness.settings) is None
    assert (await harness.status(job.id)).status == "failed"
    await process_job(harness.database, harness.settings, claimed)
    assert harness.dispatches() == 0


@pytest.mark.parametrize("change", ["role", "generation", "cancel"])
async def test_recheck_after_response_prevents_readiness(
    admin_harness: AdminHarness,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    harness = admin_harness
    job = await harness.enqueue()
    original = harness.env.handle

    async def respond(request: httpx.Request) -> httpx.Response:
        response = await original(request)
        if str(request.url) == RESOURCE + "/responses":
            if change == "role":
                harness.settings.ai_admin_ids = "other-admin"
            elif change == "generation":
                await harness.env.manager.select_model("model-b")
            else:
                await harness.client.post(f"/api/personal-ai/tests/{job.id}/cancel")
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        monkeypatch.setattr(harness.env.manager.transport, "http", PersonalHTTP(http))
        await harness.run()
    assert not (await harness.env.manager.status()).ready
    assert harness.dispatches() == 1


async def test_cancel_interrupts_waiting_inference(
    admin_harness: AdminHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = admin_harness
    started, stopped = anyio.Event(), anyio.Event()
    job = await harness.enqueue()

    async def respond(request: httpx.Request) -> httpx.Response:
        if str(request.url) == RESOURCE + "/responses":
            started.set()
            try:
                await anyio.sleep_forever()
            finally:
                stopped.set()
        return await harness.env.handle(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        monkeypatch.setattr(harness.env.manager.transport, "http", PersonalHTTP(http))
        with anyio.fail_after(5):
            async with anyio.create_task_group() as group:
                group.start_soon(harness.run)
                await started.wait()
                response = await harness.client.post(f"/api/personal-ai/tests/{job.id}/cancel")
                assert response.json()["status"] == "cancelled"
                await stopped.wait()
    assert not (await harness.env.manager.status()).ready


async def test_claim_serializes_ai_lane(admin_harness: AdminHarness) -> None:
    await admin_harness.enqueue()
    await admin_harness.claim()
    async with admin_harness.database.sessions.begin() as session:
        session.add(
            JobRow(
                id="other-ai",
                user_id="local-developer",
                kind="chat",
                status="queued",
            )
        )
    assert await claim_job(admin_harness.database.sessions, admin_harness.settings) is None


async def test_uncertain_stream_failure_is_terminal(admin_harness: AdminHarness) -> None:
    harness = admin_harness
    harness.env.stream = b"event: response.created\ndata: {}\n\n"
    job = await harness.enqueue()
    await harness.run()
    assert (await harness.status(job.id)).status == "failed"
    assert harness.dispatches() == 1
    assert await claim_job(harness.database.sessions, harness.settings) is None
    assert not (await harness.env.manager.status()).ready


async def test_expired_deadline_prevents_dispatch(admin_harness: AdminHarness) -> None:
    harness = admin_harness
    queued = await harness.enqueue()
    claimed = await harness.claim()
    pin = AdminTestPayload.model_validate_json(claimed.payload_json)
    claimed.payload_json = pin.model_copy(
        update={"deadline": now() - timedelta(seconds=1)}
    ).model_dump_json()
    await process_job(harness.database, harness.settings, claimed)
    assert (await harness.status(queued.id)).status == "failed"
    assert harness.dispatches() == 0


MEMBER_LEFT: Final = (
    "Connection test cancelled: the administrator who started it is no longer an active user "
    "with a Team"
)


async def leave(harness: AdminHarness) -> None:
    """local-developer loses the Team in a transaction of its own (it takes only the org lock)."""
    async with harness.database.sessions.begin() as session:
        record = await org_store.user_record(session, org_store.LOCAL_DEVELOPER)
        assert record is not None
        await org_store.update_user(
            session,
            org_store.LOCAL_DEVELOPER,
            org_store.LOCAL_DEVELOPER,
            expected_version=record.version,
            team_id=None,
        )


@pytest.mark.parametrize("change", ["no-team", "inactive"])
async def test_a_queued_test_is_cancelled_when_its_administrator_leaves(
    admin_harness: AdminHarness, change: str
) -> None:
    # Given a queued connection test of local-developer
    harness = admin_harness
    job = await harness.enqueue()

    # When local-developer loses the Team, or is deactivated while another admin stays
    async with harness.database.sessions.begin() as session:
        if change == "inactive":
            await org_store.create_user(
                session,
                org_store.LOCAL_DEVELOPER,
                staff_id="adm2",
                display_name="Admin two",
                team_id="T0001",
                is_admin=True,
            )
        record = await org_store.user_record(session, org_store.LOCAL_DEVELOPER)
        assert record is not None
        await org_store.update_user(
            session,
            org_store.LOCAL_DEVELOPER,
            org_store.LOCAL_DEVELOPER,
            expected_version=record.version,
            **({"team_id": None} if change == "no-team" else {"active": False}),
        )

    # And the worker runs the job
    await harness.run()

    # Then the job is cancelled with the sentence, nothing was dispatched and nothing is ready
    async with harness.database.sessions() as session:
        row = await session.get(JobRow, job.id)
        assert row is not None
        assert (row.status, row.error) == ("cancelled", MEMBER_LEFT)
    assert harness.dispatches() == 0
    assert not (await harness.env.manager.status()).ready


async def test_a_running_test_is_cancelled_when_its_administrator_leaves_during_inference(
    admin_harness: AdminHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a running connection test whose provider response never arrives
    harness = admin_harness
    started, stopped = anyio.Event(), anyio.Event()
    job = await harness.enqueue()

    async def respond(request: httpx.Request) -> httpx.Response:
        if str(request.url) == RESOURCE + "/responses":
            harness.env.requests.append(request)
            started.set()
            try:
                await anyio.sleep_forever()
            finally:
                stopped.set()
        return await harness.env.handle(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        monkeypatch.setattr(harness.env.manager.transport, "http", PersonalHTTP(http))
        with anyio.fail_after(10):
            async with anyio.create_task_group() as group:
                group.start_soon(harness.run)
                await started.wait()

                # When local-developer loses the Team during inference
                await leave(harness)

            # Then the watch loop stops the waiting inference
            await stopped.wait()

    # And the job is cancelled with the sentence, after one dispatch, and nothing is ready
    async with harness.database.sessions() as session:
        row = await session.get(JobRow, job.id)
        assert row is not None
        assert (row.status, row.error) == ("cancelled", MEMBER_LEFT)
    assert harness.dispatches() == 1
    assert not (await harness.env.manager.status()).ready


async def test_a_test_is_cancelled_when_its_administrator_leaves_after_readiness_is_saved(
    admin_harness: AdminHarness, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a connection test whose readiness commit loses its administrator between the readiness
    # save and the guard after it
    harness = admin_harness
    job = await harness.enqueue()
    original = admin_test_worker.commit_readiness
    guards: list[int] = []

    async def commit_readiness(
        *args: Any, guard: Callable[[], Awaitable[None]], **kwargs: Any
    ) -> None:
        async def wrapped() -> None:
            guards.append(len(guards) + 1)
            if len(guards) == 2:
                await leave(harness)
            await guard()

        await original(*args, guard=wrapped, **kwargs)

    monkeypatch.setattr(admin_test_worker, "commit_readiness", commit_readiness)

    # When the worker runs the job and the provider answers
    with anyio.fail_after(10):
        await harness.run()

    # Then the guard after the save stops it: the job is cancelled with the sentence, the guard ran
    # twice, one request was dispatched and the saved readiness was rolled back
    async with harness.database.sessions() as session:
        row = await session.get(JobRow, job.id)
        assert row is not None
        assert (row.status, row.error) == ("cancelled", MEMBER_LEFT)
    assert guards == [1, 2]
    assert harness.dispatches() == 1
    assert not (await harness.env.manager.status()).ready
