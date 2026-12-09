import json
from collections.abc import AsyncIterator
from dataclasses import FrozenInstanceError
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from test_objects import seed
from test_personal_workflow import TestConnection, enqueue
from test_personal_workflow import connection as connection
from test_personal_workflow import personal_client as personal_client

from harbor.assistant.runtime import ACCEPTED_PROMPT_VERSION
from harbor.assistant.seams import TOOL_OBSERVED, ToolObservation
from harbor.config import Settings
from harbor.main import create_app
from harbor.plugins import Config, Plugin, PluginContext
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
SEEN: list[ToolObservation] = []
TAMPERING: list[str] = []


def apply(ctx: PluginContext, config: Config) -> None:
    def observe(observation: ToolObservation) -> None:
        SEEN.append(observation)
        try:
            observation.encoded = "tampered"  # type: ignore[misc]
        except FrozenInstanceError as exc:
            TAMPERING.append(type(exc).__name__)

    ctx.on(TOOL_OBSERVED, observe)


PLUGIN = Plugin(name="qa/recorder", role="observer", description="Records tools.", apply=apply)


@pytest.fixture
def overlay(tmp_path: Path) -> Path:
    path = tmp_path / "recorder.yml"
    path.write_text(
        "insert:\n  - id: recorder\n    plugin: test_assistant_engine:PLUGIN\n", encoding="utf-8"
    )
    return path


@pytest.fixture
async def observed_client(
    settings: Settings, connection: TestConnection, overlay: Path
) -> AsyncIterator[tuple[httpx.AsyncClient, Settings]]:
    config = settings.model_copy(
        update={"personal_ai_enabled": True, "assistant_profile_overlay": overlay}
    )
    app = create_app(config)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
            base_url="http://127.0.0.1:8010",
            headers={
                "Authorization": "Bearer " + config.development_token.get_secret_value(),
                "Origin": "http://127.0.0.1:8010",
            },
        ) as client,
    ):
        await seed(client, config)
        yield client, config


async def test_observers_see_exactly_what_the_model_saw_and_cannot_change_it(
    observed_client: tuple[httpx.AsyncClient, Settings], connection: TestConnection
) -> None:
    client, config = observed_client
    SEEN.clear()
    TAMPERING.clear()
    requests: list[httpx.Request] = []
    original = connection.respond

    async def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return await original(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as provider:
        connection.transport.http.http = provider
        url, run_id, _ = await enqueue(client)
        await run_worker(config, once=True)
    turn = (await client.get(url)).json()["turns"][0]["run"]
    assert turn["status"] == "completed", turn["error"]
    assert turn["prompt_version"].startswith(f"{ACCEPTED_PROMPT_VERSION}+")
    trace = (await client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["tools"] and len(SEEN) == len(trace["tools"])
    assert TAMPERING == ["FrozenInstanceError"] * len(SEEN)
    sent = [
        item["output"]
        for item in json.loads(requests[-1].content)["input"]
        if item.get("type") == "function_call_output"
    ]
    for step, observation, output in zip(trace["tools"], SEEN, sent, strict=True):
        assert observation.encoded == output
        assert sha256(output.encode()).hexdigest() == step["output_sha256"]
        assert observation.plugin == step["plugin"]


async def test_a_turn_queued_under_another_profile_fails_closed_without_dispatch(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    overlay: Path,
) -> None:
    requests: list[httpx.Request] = []
    original = connection.respond

    async def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return await original(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as provider:
        connection.transport.http.http = provider
        url, run_id, _ = await enqueue(personal_client)
        worker = settings.model_copy(
            update={"personal_ai_enabled": True, "assistant_profile_overlay": overlay}
        )
        await run_worker(worker, once=True)
        await run_worker(worker, once=True)
    turn = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert turn["status"] == "failed" and turn["attempts"] == 1
    assert turn["prompt_version"] == ACCEPTED_PROMPT_VERSION
    assert "assistant profile changed" in turn["error"]
    assert requests == []
