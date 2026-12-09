import json

import anyio
import httpx
import pytest
from test_personal_auth_support import Environment
from test_personal_auth_support import env as env

from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import RESOURCE, PersonalAuthError, Registration
from harbor.personal_reasoning import (
    DEFAULT_EFFORT,
    DEFAULT_MODEL,
    ReasoningConfiguration,
    supported_efforts,
)

pytestmark = pytest.mark.anyio


async def test_registry_defaults_and_exact_model_matching() -> None:
    assert supported_efforts("unknown") == ("model_default",)
    assert "none" not in supported_efforts("gpt-6.1-sol")
    assert "none" in supported_efforts("gpt-5.6-luna")
    assert supported_efforts("gpt-6.1-sol-unverified") == ("model_default",)
    assert ReasoningConfiguration.for_effort("high").time_budget_seconds == 300
    assert ReasoningConfiguration.for_effort("model_default").time_budget_seconds == 120


async def test_saved_effort_retests_and_pins_wire_request(env: Environment) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == RESOURCE + "/models":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"slug": slug, "display_name": slug, "visibility": "list"}
                        for slug in ("gpt-6.1-sol", "gpt-5.6-luna")
                    ]
                },
            )
        return await env.handle(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        env.manager.http.http = client
        env.manager.transport.http.http = client
        await env.connect()
        selected = await env.manager.select_model("gpt-6.1-sol")
        ready = await env.manager.test()
        assert ready.ready
        assert "reasoning" not in json.loads(env.requests[-1].content)
        changed = await env.manager.select_effort("gpt-6.1-sol", "high", selected.generation)
        assert not changed.ready and changed.generation != selected.generation
        with pytest.raises(PersonalAuthError):
            await env.manager.select_effort("gpt-6.1-sol", "low", selected.generation)
        ready = await env.manager.test()
        assert ready.ready and ready.tested_effort == "high"
        assert json.loads(env.requests[-1].content)["reasoning"] == {"effort": "high"}
        assert env.requests[-1].extensions["timeout"]["read"] > 290
        unchanged = await env.manager.select_effort("gpt-6.1-sol", "high", ready.generation)
        assert unchanged == ready
        await env.manager.select_model("gpt-5.6-luna")
        assert (await env.manager.status()).effort == "model_default"
        assert (await env.manager.select_model("gpt-6.1-sol")).effort == "high"
        await env.manager.disconnect()
        await env.connect()
        assert (await env.manager.status()).effort == "high"
        assert not (await env.manager.status()).ready
        state = await env.manager.repository.load()
        await env.manager.repository.save(
            state.model_copy(
                update={"registration": Registration(client_id="other", subject="other-account")}
            )
        )
        assert (await env.manager.status()).effort == "model_default"
        assert not (await env.manager.status()).ready


async def test_sol_high_is_the_default_until_the_owner_chooses(env: Environment) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == RESOURCE + "/models":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"slug": slug, "display_name": slug, "visibility": "list"}
                        for slug in (DEFAULT_MODEL, "gpt-5.6-terra")
                    ]
                },
            )
        return await env.handle(request)

    assert (DEFAULT_MODEL, DEFAULT_EFFORT) == ("gpt-5.6-sol", "high")
    assert DEFAULT_EFFORT in supported_efforts(DEFAULT_MODEL)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        env.manager.http.http = client
        env.manager.transport.http.http = client
        initial = await env.manager.status()
        assert initial.model == DEFAULT_MODEL and not initial.connected
        await env.connect()
        default = await env.manager.status()
        assert (default.model, default.effort, default.time_budget_seconds) == (
            DEFAULT_MODEL,
            "high",
            300,
        )
        assert not default.ready
        ready = await env.manager.test()
        assert ready.ready and ready.tested_effort == "high"
        request = json.loads(env.requests[-1].content)
        assert (request["model"], request["reasoning"]) == (DEFAULT_MODEL, {"effort": "high"})
        assert (await env.manager.select_model("gpt-5.6-terra")).effort == "model_default"
        selected = await env.manager.select_model(DEFAULT_MODEL)
        assert selected.effort == "high"
        await env.manager.select_effort(DEFAULT_MODEL, "medium", selected.generation)
        await env.manager.select_model("gpt-5.6-terra")
        again = PersonalConnection(env.path, "owner", store=env.store, http=env.http)
        assert (await again.status()).model == "gpt-5.6-terra"
        assert (await env.manager.select_model(DEFAULT_MODEL)).effort == "medium"


async def test_unknown_model_rejects_explicit_effort(env: Environment) -> None:
    await env.connect()
    selected = await env.manager.select_model("model-a")
    with pytest.raises(PersonalAuthError):
        await env.manager.select_effort("model-a", "high", selected.generation)
    assert (await env.manager.status()).generation == selected.generation


async def test_old_test_receipt_requires_explicit_retest(env: Environment) -> None:
    await env.connect()
    await env.manager.select_model("model-a")
    state = await env.manager.repository.load()
    await env.manager.repository.save(state.model_copy(update={"tested_model": "model-a"}))
    status = await env.manager.status()
    assert status.connected and not status.ready
    assert (await env.manager.test()).ready


async def test_transport_obeys_remaining_deadline(env: Environment) -> None:
    calls = 0

    async def wait(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert 0 < request.extensions["timeout"]["read"] <= 0.1
        await anyio.sleep_forever()
        raise AssertionError("Unreachable")

    async with httpx.AsyncClient(transport=httpx.MockTransport(wait)) as client:
        env.manager.transport.http.http = client
        await env.connect()
        token = await env.manager.access_token()
        with pytest.raises(TimeoutError), anyio.fail_after(0.1):
            await env.manager.transport.respond(
                bearer=token,
                model="gpt-6.1-sol",
                input="Test",
                reasoning=ReasoningConfiguration.for_effort("max"),
            )
    assert calls == 1
