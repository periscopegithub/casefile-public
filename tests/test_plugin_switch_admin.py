from collections.abc import AsyncIterator

import httpx
import pytest
from admin_test_support import AdminHarness
from pydantic import SecretStr
from test_plugin_switch_runtime import change

from harbor.admin_test_contracts import AdminTestPayload
from harbor.main import create_app
from harbor.personal_auth_http import PersonalHTTP
from harbor.personal_auth_types import SavedState

pytestmark = pytest.mark.anyio
pytest_plugins = ["admin_test_support"]


@pytest.fixture
async def plugin_admin(admin_harness: AdminHarness) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(admin_harness.settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url="http://127.0.0.1:8123",
            headers=admin_harness.client.headers,
        ) as client,
    ):
        yield client


async def test_connection_test_queue_pins_fresh_database_composition(
    admin_harness: AdminHarness,
    plugin_admin: httpx.AsyncClient,
) -> None:
    switched = await change(plugin_admin, "tool-case-timeline", False)
    assert switched.status_code == 200

    await admin_harness.enqueue()
    job = await admin_harness.claim()

    pin = AdminTestPayload.model_validate_json(job.payload_json)
    assert pin.assistant_fingerprint == switched.json()["fingerprint"]


async def test_switch_cancels_pending_connection_test_without_dispatch(
    admin_harness: AdminHarness,
    plugin_admin: httpx.AsyncClient,
) -> None:
    job = await admin_harness.enqueue()

    switched = await change(plugin_admin, "tool-case-timeline", False)

    assert switched.status_code == 200
    assert (await admin_harness.status(job.id)).status == "cancelled"
    assert admin_harness.dispatches() == 0


async def test_local_connection_test_checks_switches_immediately_before_dispatch(
    admin_harness: AdminHarness,
    plugin_admin: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = admin_harness.env.manager.access_token

    async def token(expected_generation: str | None = None) -> SecretStr:
        value = await original(expected_generation)
        assert (await change(plugin_admin, "tool-case-timeline", False)).status_code == 200
        return value

    monkeypatch.setattr(admin_harness.env.manager, "access_token", token)

    response = await plugin_admin.post("/api/personal-ai/test")

    assert response.status_code == 503
    assert admin_harness.dispatches() == 0
    assert not (await admin_harness.env.manager.status()).ready


async def test_switch_during_local_readiness_save_cannot_leave_stale_readiness(
    admin_harness: AdminHarness,
    plugin_admin: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repository = admin_harness.env.manager.repository
    original = repository.save

    async def save(state: SavedState) -> None:
        await original(state)
        if state.tested_model is not None:
            assert (await change(plugin_admin, "tool-case-timeline", False)).status_code == 200

    monkeypatch.setattr(repository, "save", save)

    response = await plugin_admin.post("/api/personal-ai/test")

    assert response.status_code == 503
    assert admin_harness.dispatches() == 1
    assert not (await admin_harness.env.manager.status()).ready


async def test_switch_during_admin_test_response_cancels_it_without_readiness(
    admin_harness: AdminHarness,
    plugin_admin: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = await admin_harness.enqueue()

    async def respond(request: httpx.Request) -> httpx.Response:
        response = await admin_harness.env.handle(request)
        if request.url.path.endswith("/responses"):
            assert (await change(plugin_admin, "tool-case-timeline", False)).status_code == 200
        return response

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        monkeypatch.setattr(admin_harness.env.manager.transport, "http", PersonalHTTP(http))
        await admin_harness.run()

    assert (await admin_harness.status(job.id)).status == "cancelled"
    assert admin_harness.dispatches() == 1
    assert not (await admin_harness.env.manager.status()).ready
