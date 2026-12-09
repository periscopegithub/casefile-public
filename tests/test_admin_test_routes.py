import anyio
import org_fixture
import pytest
from admin_test_support import AdminHarness
from sqlalchemy import select

from harbor.ai_events import AdminEventRow
from harbor.model_allowance import model_calls_today
from harbor.org_rules import ACCOUNT_NOT_SET_UP, NO_TEAM
from harbor.organisation_ai import usage_report

pytest_plugins = ["admin_test_support"]
pytestmark = pytest.mark.anyio

UNKNOWN, UNKNOWN_TOKEN = "nobody", "connection-test-unknown-test-token-padding"
D16_AI_ADMINS = ("local-developer", "zoe", "ida", UNKNOWN)
AI_ADMINS_ONLY = "Organisation AI settings are limited to AI administrators"


@pytest.mark.parametrize(
    "person,sentence",
    [
        (UNKNOWN, ACCOUNT_NOT_SET_UP),
        ("ida", ACCOUNT_NOT_SET_UP),
        ("zoe", NO_TEAM),
        ("ana", AI_ADMINS_ONLY),
    ],
    ids=["unknown", "inactive", "without-a-team", "not-an-ai-administrator"],
)
async def test_connection_tests_need_an_active_ai_administrator_with_a_team(
    admin_harness: AdminHarness, org: org_fixture.Org, person: str, sentence: str
) -> None:
    # Given D16, every identity but ana listed as an AI administrator, and a test that
    # local-developer, an active user in T0001, started and can read
    harness = admin_harness
    extra = {UNKNOWN: UNKNOWN_TOKEN}
    harness.settings.development_users = org_fixture.development_settings(
        harness.settings, extra=extra
    ).development_users
    harness.settings.ai_admin_ids = ",".join(D16_AI_ADMINS)
    job = await harness.enqueue()
    assert (await harness.status(job.id)).status == "queued"
    token = extra.get(person) or org_fixture.TOKENS[person]
    headers = {"Authorization": f"Bearer {token}"}

    # When the person reads that test, starts another and cancels the first
    read = await harness.client.get(f"/api/personal-ai/tests/{job.id}", headers=headers)
    started = await harness.client.post(
        "/api/personal-ai/tests",
        json={"expected_generation": "generation", "idempotency_key": "another"},
        headers=headers,
    )
    cancelled = await harness.client.post(
        f"/api/personal-ai/tests/{job.id}/cancel", headers=headers
    )

    # Then all three are refused with the sentence, the first test is still queued, and no
    # other test was queued or counted
    assert (read.status_code, read.json()) == (403, {"detail": sentence})
    assert (started.status_code, started.json()) == (403, {"detail": sentence})
    assert (cancelled.status_code, cancelled.json()) == (403, {"detail": sentence})
    assert (await harness.status(job.id)).status == "queued"
    assert await model_calls_today(harness.settings, harness.database.sessions) == (1, 20)


async def test_polling_and_replay_do_not_repeat_inference(admin_harness: AdminHarness) -> None:
    harness = admin_harness
    first = await harness.enqueue("repeat")
    assert first.status == "queued" and harness.dispatches() == 0
    assert (await harness.enqueue("repeat")).id == first.id
    assert await model_calls_today(harness.settings, harness.database.sessions) == (1, 20)
    await harness.run()
    assert (await harness.status(first.id)).status == "completed"
    assert (await harness.env.manager.status()).ready
    assert (await harness.enqueue("repeat")).status == "completed"
    assert harness.dispatches() == 1
    report = await usage_report(harness.database)
    assert [(person.tests, person.model_requests, person.tokens) for person in report.today] == [
        (1, 1, 5)
    ]


async def test_concurrent_duplicate_attaches_once(admin_harness: AdminHarness) -> None:
    ids: list[str] = []

    async def submit() -> None:
        ids.append((await admin_harness.enqueue("concurrent")).id)

    async with anyio.create_task_group() as group:
        group.start_soon(submit)
        group.start_soon(submit)
    assert len(set(ids)) == 1
    assert await model_calls_today(admin_harness.settings, admin_harness.database.sessions) == (
        1,
        20,
    )


async def test_generation_and_idempotency_conflicts(admin_harness: AdminHarness) -> None:
    await admin_harness.enqueue("same-key")
    response = await admin_harness.client.post(
        "/api/personal-ai/tests",
        json={
            "expected_generation": "changed",
            "idempotency_key": "same-key",
        },
    )
    assert response.status_code == 409
    response = await admin_harness.client.post(
        "/api/personal-ai/tests",
        json={
            "expected_generation": "changed",
            "idempotency_key": "new-key",
        },
    )
    assert response.status_code == 409
    assert admin_harness.dispatches() == 0


@pytest.mark.parametrize(
    "path,method", [("", "POST"), ("/unknown", "GET"), ("/unknown/cancel", "POST")]
)
async def test_every_route_requires_current_administrator(
    admin_harness: AdminHarness,
    path: str,
    method: str,
) -> None:
    admin_harness.settings.ai_admin_ids = "other-admin"
    response = await admin_harness.client.request(
        method,
        "/api/personal-ai/tests" + path,
        json={"expected_generation": "generation", "idempotency_key": "key"},
    )
    assert response.status_code == 403


async def test_cancelled_queued_test_is_terminal_and_counted_once(
    admin_harness: AdminHarness,
) -> None:
    job = await admin_harness.enqueue()
    url = f"/api/personal-ai/tests/{job.id}/cancel"
    assert (await admin_harness.client.post(url)).json()["status"] == "cancelled"
    assert (await admin_harness.client.post(url)).json()["status"] == "cancelled"
    async with admin_harness.database.sessions() as session:
        assert len(list(await session.scalars(select(AdminEventRow)))) == 1
    assert not (await admin_harness.env.manager.status()).ready
    assert admin_harness.dispatches() == 0


async def test_queue_bound_and_private_no_store(admin_harness: AdminHarness) -> None:
    job = await admin_harness.enqueue()
    generation = (await admin_harness.env.manager.status()).generation
    response = await admin_harness.client.post(
        "/api/personal-ai/tests",
        json={
            "expected_generation": generation,
            "idempotency_key": "second",
        },
    )
    assert response.status_code == 409
    response = await admin_harness.client.get(f"/api/personal-ai/tests/{job.id}")
    assert response.headers["cache-control"] == "private, no-store"
    assert set(response.json()) == {"id", "status", "error"}


async def test_allowance_failure_does_not_create_job(admin_harness: AdminHarness) -> None:
    admin_harness.settings.daily_model_calls = 0
    generation = (await admin_harness.env.manager.status()).generation
    response = await admin_harness.client.post(
        "/api/personal-ai/tests",
        json={
            "expected_generation": generation,
            "idempotency_key": "exhausted",
        },
    )
    assert response.status_code == 429
    assert await model_calls_today(admin_harness.settings, admin_harness.database.sessions) == (
        0,
        0,
    )
