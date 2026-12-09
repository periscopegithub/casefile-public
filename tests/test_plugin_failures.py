import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import anyio
import httpx
import pytest
from pydantic import SecretStr
from test_objects import seed
from test_personal_workflow import BASE, TestConnection, enqueue
from test_personal_workflow import connection as connection
from test_personal_workflow import personal_client as personal_client

from harbor.analytical_engine import AnalyticalEngine
from harbor.assistant.seams import HOSTED_INFERENCE, MODES, TOOL_OBSERVED, ToolObservation
from harbor.config import Settings
from harbor.database import Database, JobRow, SessionFactory, now
from harbor.inference import Inference, InferenceUnavailable, Model
from harbor.jobs import claim_job, unexpected_failure
from harbor.main import create_app
from harbor.plugins import Config, Plugin, PluginContext
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
FAILURES: list[str] = []


def apply_failing_observer(ctx: PluginContext, config: Config) -> None:
    def observe(observation: ToolObservation) -> None:
        if FAILURES:
            raise RuntimeError(FAILURES.pop())

    ctx.on(TOOL_OBSERVED, observe)


def apply_broken_hosted(ctx: PluginContext, config: Config) -> None:
    def build(settings: Settings, sessions: SessionFactory) -> Inference:
        raise TypeError("hosted provider bug")

    ctx.provide(HOSTED_INFERENCE, build)


class LeakyInference(Inference):
    async def generate(self, prompt: str, model: type[Model]) -> Model:
        raise FileNotFoundError("/nonexistent/provider/E001-SENTINEL-credentials.json")


def apply_leaky_live(ctx: PluginContext, config: Config) -> None:
    ctx.get(MODES).add("live", "Hosted Live AI whose provider leaks text in its errors.")
    ctx.provide(HOSTED_INFERENCE, LeakyInference)


def apply_silent_observer(ctx: PluginContext, config: Config) -> None:
    def observe(observation: ToolObservation) -> None:
        raise InferenceUnavailable()

    ctx.on(TOOL_OBSERVED, observe)


def apply_broken_live(ctx: PluginContext, config: Config) -> None:
    ctx.get(MODES).add("live", "Hosted Live AI whose client cannot be built.")
    apply_broken_hosted(ctx, config)


def apply_stopping_observer(ctx: PluginContext, config: Config) -> None:
    def observe(observation: ToolObservation) -> None:
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        raise RuntimeError("plugin failed while the worker was being stopped")

    ctx.on(TOOL_OBSERVED, observe)


def apply_task_group_observer(ctx: PluginContext, config: Config) -> None:
    async def observe(observation: ToolObservation) -> None:
        if not FAILURES:
            return
        FAILURES.pop()

        async def child() -> None:
            raise RuntimeError("child task failed")

        async with asyncio.TaskGroup() as group:
            group.create_task(child())

    ctx.on(TOOL_OBSERVED, observe)


FAILING_OBSERVER = Plugin(
    name="qa/failing-observer",
    role="observer",
    description="Raises once for each queued failure.",
    apply=apply_failing_observer,
)
BROKEN_HOSTED = Plugin(
    name="qa/broken-hosted",
    role="model",
    description="A hosted provider whose client cannot be built.",
    apply=apply_broken_hosted,
    provides=(HOSTED_INFERENCE.name,),
)
BROKEN_LIVE = Plugin(
    name="qa/broken-live",
    role="model",
    description="Adds Live AI with a hosted provider whose client cannot be built.",
    apply=apply_broken_live,
    provides=(HOSTED_INFERENCE.name,),
    requires=(MODES.name,),
)
LEAKY_LIVE = Plugin(
    name="qa/leaky-live",
    role="model",
    description="Adds Live AI with a provider whose errors quote secrets.",
    apply=apply_leaky_live,
    provides=(HOSTED_INFERENCE.name,),
    requires=(MODES.name,),
)
SILENT_OBSERVER = Plugin(
    name="qa/silent-observer",
    role="observer",
    description="Refuses with an empty message.",
    apply=apply_silent_observer,
)
TASK_GROUP_OBSERVER = Plugin(
    name="qa/task-group-observer",
    role="observer",
    description="Fails inside an asyncio task group once for each queued failure.",
    apply=apply_task_group_observer,
)
STOPPING_OBSERVER = Plugin(
    name="qa/stopping-observer",
    role="observer",
    description="Fails while the worker is asked to stop.",
    apply=apply_stopping_observer,
)


def unexpected(kind: str) -> str:
    return f"Unexpected assistant error ({kind}); no automatic retry"


def live(settings: Settings, overlay: Path, plugin: str) -> Settings:
    overlay.write_text(
        "replace:\n  - id: model-hosted-live\n    disabled: true\n"
        f"insert:\n  - id: qa-live\n    plugin: test_plugin_failures:{plugin}\n",
        encoding="utf-8",
    )
    return settings.model_copy(
        update={
            "assistant_profile_overlay": overlay,
            "ai_provider": "cloudflare",
            "cloudflare_free_plan_confirmed": True,
            "cloudflare_account_id": "test-account",
            "cloudflare_api_token": SecretStr("test-token"),
        }
    )


@asynccontextmanager
async def client_for(config: Settings) -> AsyncIterator[httpx.AsyncClient]:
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
        yield client


async def ask(client: httpx.AsyncClient, mode: str = "evidence_search") -> tuple[str, str]:
    created = await client.post(BASE, json={})
    assert created.status_code == 201, created.text
    url = f"{BASE}/{created.json()['id']}"
    body = {
        "question": "What does the source state?",
        "mode": mode,
        "request_id": str(uuid4()),
        "selected_ids": [],
    }
    sent = await client.post(url + "/turns", json=body)
    assert sent.status_code == 202, sent.text
    return url, sent.json()["id"]


async def turn(client: httpx.AsyncClient, url: str) -> dict[str, Any]:
    return (await client.get(url)).json()["turns"][0]["run"]


def logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("assistant.unexpected_error")
    ]


async def test_a_failing_observer_stops_only_its_own_turn(
    settings: Settings,
    connection: TestConnection,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    overlay = tmp_path / "failing.yml"
    overlay.write_text(
        "insert:\n  - id: failing-observer\n    plugin: test_plugin_failures:FAILING_OBSERVER\n",
        encoding="utf-8",
    )
    config = settings.model_copy(
        update={"personal_ai_enabled": True, "assistant_profile_overlay": overlay}
    )
    FAILURES[:] = ["observer bug with case text E001"]
    async with client_for(config) as client:
        url, run_id, _ = await enqueue(client)
        with caplog.at_level(logging.ERROR, logger="harbor.worker"):
            await run_worker(config, once=True)
        failed = await turn(client, url)
        assert (failed["status"], failed["attempts"]) == ("failed", 1)
        assert failed["error"] == unexpected("RuntimeError")
        trace = (await client.get(url + f"/turns/{run_id}/trace")).json()
        assert trace["outcome"] == "failed"
        assert [step["outcome"] for step in trace["tools"]] == ["completed"]
        [line] = logged(caplog)
        assert run_id in line and "RuntimeError" in line
        assert "apply_failing_observer.<locals>.observe" in line
        assert "E001" not in line and "observer bug" not in line

        calls = connection.calls
        await run_worker(config, once=True)
        assert connection.calls == calls
        assert (await turn(client, url))["attempts"] == 1

        next_url, _, _ = await enqueue(client)
        connection.calls = 0
        await run_worker(config, once=True)
        assert (await turn(client, next_url))["status"] == "completed"


async def test_an_unexpected_error_in_the_connection_watch_fails_the_turn_closed(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checked = AnalyticalEngine.check_connection

    async def check(engine: AnalyticalEngine) -> None:
        if "watch" in anyio.get_current_task().name:
            await connection.started.wait()
            raise TypeError("status shape changed")
        await checked(engine)

    monkeypatch.setattr(AnalyticalEngine, "check_connection", check)
    connection.behavior = "wait"
    url, run_id, _ = await enqueue(personal_client)
    worker = settings.model_copy(update={"personal_ai_enabled": True})
    with anyio.fail_after(30):
        await run_worker(worker, once=True)
    run = await turn(personal_client, url)
    assert (run["status"], run["attempts"]) == ("failed", 1)
    assert run["error"] == unexpected("TypeError")
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["outcome"] == "failed"
    assert connection.calls == 1
    await run_worker(worker, once=True)
    assert connection.calls == 1


async def test_an_unexpected_error_building_the_connection_fails_the_turn_closed(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, run_id, _ = await enqueue(personal_client)

    def broken(*_: object) -> TestConnection:
        raise TypeError("connection provider bug")

    monkeypatch.setattr("harbor.assistant.models.PersonalConnection", broken)
    worker = settings.model_copy(update={"personal_ai_enabled": True})
    await run_worker(worker, once=True)
    run = await turn(personal_client, url)
    assert (run["status"], run["attempts"]) == ("failed", 1)
    assert run["error"] == unexpected("TypeError")
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert (trace["outcome"], trace["tools"]) == ("failed", [])
    assert connection.calls == 0


async def test_a_broken_hosted_provider_leaves_evidence_search_working(
    settings: Settings, tmp_path: Path
) -> None:
    overlay = tmp_path / "broken-hosted.yml"
    overlay.write_text(
        "replace:\n  - id: model-hosted-live\n    disabled: true\n"
        "insert:\n  - id: broken-hosted\n    plugin: test_plugin_failures:BROKEN_HOSTED\n",
        encoding="utf-8",
    )
    config = settings.model_copy(update={"assistant_profile_overlay": overlay})
    async with client_for(config) as client:
        url, _ = await ask(client)
        await run_worker(config, once=True)
        run = await turn(client, url)
        assert run["status"] == "completed", run["error"]


async def test_an_unexpected_error_in_a_chat_turn_fails_it_closed_without_retry(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async with client_for(settings) as client:
        url, run_id = await ask(client)

        async def broken(*_: object) -> None:
            raise KeyError("evidence index E001")

        monkeypatch.setattr("harbor.worker.investigate", broken)
        with caplog.at_level(logging.ERROR, logger="harbor.worker"):
            await run_worker(settings, once=True)
        run = await turn(client, url)
        assert (run["status"], run["attempts"]) == ("failed", 1)
        assert run["error"] == unexpected("KeyError")
        [line] = logged(caplog)
        assert run_id in line and "KeyError" in line and "E001" not in line
        await run_worker(settings, once=True)
        assert (await turn(client, url))["attempts"] == 1


async def test_a_stop_request_during_a_plugin_failure_still_stops_the_worker(
    settings: Settings, connection: TestConnection, tmp_path: Path
) -> None:
    overlay = tmp_path / "stopping.yml"
    overlay.write_text(
        "insert:\n  - id: stopping-observer\n    plugin: test_plugin_failures:STOPPING_OBSERVER\n",
        encoding="utf-8",
    )
    config = settings.model_copy(
        update={"personal_ai_enabled": True, "assistant_profile_overlay": overlay}
    )
    async with client_for(config) as client:
        url, run_id, _ = await enqueue(client)
        with pytest.raises(asyncio.CancelledError):
            await run_worker(config, once=True)
        task = asyncio.current_task()
        assert task is not None and task.uncancel() == 0
        assert (await turn(client, url))["status"] == "running"
        calls = connection.calls
        database = Database(config)
        try:
            async with database.sessions.begin() as session:
                job = await session.get(JobRow, run_id)
                assert job is not None
                job.lease_until = now() - timedelta(seconds=1)
            assert await claim_job(database.sessions, config) is None
        finally:
            await database.close()
        run = await turn(client, url)
        assert (run["status"], run["attempts"]) == ("failed", 1)
        assert "interrupted; no automatic retry" in run["error"]
        assert connection.calls == calls


async def test_a_plugin_task_group_failure_is_not_taken_for_a_stop_request(
    settings: Settings, connection: TestConnection, tmp_path: Path
) -> None:
    overlay = tmp_path / "task-group.yml"
    overlay.write_text(
        "insert:\n  - id: task-group-observer\n"
        "    plugin: test_plugin_failures:TASK_GROUP_OBSERVER\n",
        encoding="utf-8",
    )
    config = settings.model_copy(
        update={"personal_ai_enabled": True, "assistant_profile_overlay": overlay}
    )
    FAILURES[:] = ["once"]
    task = asyncio.current_task()
    assert task is not None
    try:
        async with client_for(config) as client:
            url, _, _ = await enqueue(client)
            await run_worker(config, once=True)
            run = await turn(client, url)
            assert (run["status"], run["attempts"]) == ("failed", 1)
            assert run["error"] == unexpected("RuntimeError")
            next_url, _, _ = await enqueue(client)
            connection.calls = 0
            await run_worker(config, once=True)
            assert (await turn(client, next_url))["status"] == "completed"
    finally:
        while task.cancelling():
            task.uncancel()


async def test_a_broken_hosted_provider_fails_a_live_turn_closed(
    settings: Settings, tmp_path: Path
) -> None:
    overlay = tmp_path / "broken-live.yml"
    overlay.write_text(
        "replace:\n  - id: model-hosted-live\n    disabled: true\n"
        "insert:\n  - id: broken-live\n    plugin: test_plugin_failures:BROKEN_LIVE\n",
        encoding="utf-8",
    )
    config = settings.model_copy(
        update={
            "assistant_profile_overlay": overlay,
            "ai_provider": "cloudflare",
            "cloudflare_free_plan_confirmed": True,
            "cloudflare_account_id": "test-account",
            "cloudflare_api_token": SecretStr("test-token"),
        }
    )
    async with client_for(config) as client:
        url, _ = await ask(client, "live")
        await run_worker(config, once=True)
        run = await turn(client, url)
        assert (run["status"], run["attempts"]) == ("failed", 1)
        assert run["error"] == unexpected("TypeError")
        await run_worker(config, once=True)
        assert (await turn(client, url))["attempts"] == 1


async def test_the_logged_location_names_plugin_code_not_library_internals(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def plugin_handler() -> None:
        json.loads("{case text E001")

    with pytest.raises(ValueError) as raised:
        plugin_handler()
    with caplog.at_level(logging.ERROR, logger="harbor.worker"):
        message = unexpected_failure(JobRow(id="job-1"), raised.value)
    assert message == unexpected("JSONDecodeError")
    [line] = logged(caplog)
    assert line.startswith("assistant.unexpected_error job=job-1 error=JSONDecodeError at ")
    assert "<locals>.plugin_handler:" in line and "json." not in line and "E001" not in line


async def test_a_live_provider_error_text_is_never_stored_or_logged(
    settings: Settings, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    config = live(settings, tmp_path / "leaky-live.yml", "LEAKY_LIVE")
    async with client_for(config) as client:
        url, run_id = await ask(client, "live")
        with caplog.at_level(logging.ERROR, logger="harbor.worker"):
            await run_worker(config, once=True)
        run = await turn(client, url)
        assert (run["status"], run["attempts"]) == ("failed", 1)
        assert run["error"] == unexpected("FileNotFoundError")
        [line] = logged(caplog)
        assert run_id in line and "SENTINEL" not in line and "E001" not in line
        assert all("SENTINEL" not in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("stop", [False, True])
async def test_a_failing_invalidate_keeps_the_reason_and_any_stop_request(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    stop: bool,
) -> None:
    async def invalidate(expected_generation: str, reason: object) -> None:
        if stop:
            task = asyncio.current_task()
            assert task is not None
            task.cancel()
        raise TypeError("invalidate bug")

    connection.behavior = "provider_quota"
    connection.invalidate = invalidate  # type: ignore[method-assign]
    url, _, _ = await enqueue(personal_client)
    worker = settings.model_copy(update={"personal_ai_enabled": True})
    if stop:
        with pytest.raises(asyncio.CancelledError):
            await run_worker(worker, once=True)
        task = asyncio.current_task()
        assert task is not None and task.uncancel() == 0
        assert (await turn(personal_client, url))["status"] == "running"
    else:
        await run_worker(worker, once=True)
        run = await turn(personal_client, url)
        assert (run["status"], run["attempts"]) == ("failed", 1)
        assert run["error"].startswith("Organisation AI unavailable (")


async def test_a_refusal_without_a_message_still_fails_with_one(
    settings: Settings, connection: TestConnection, tmp_path: Path
) -> None:
    overlay = tmp_path / "silent.yml"
    overlay.write_text(
        "insert:\n  - id: silent-observer\n    plugin: test_plugin_failures:SILENT_OBSERVER\n",
        encoding="utf-8",
    )
    config = settings.model_copy(
        update={"personal_ai_enabled": True, "assistant_profile_overlay": overlay}
    )
    async with client_for(config) as client:
        url, _, _ = await enqueue(client)
        await run_worker(config, once=True)
        run = await turn(client, url)
        assert (run["status"], run["error"]) == (
            "failed",
            "Unexpected assistant error; no automatic retry",
        )


async def test_a_cancellation_leaked_by_the_connection_still_fails_with_a_message(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checked = AnalyticalEngine.check_connection

    async def check(engine: AnalyticalEngine) -> None:
        if "watch" in anyio.get_current_task().name:
            raise asyncio.CancelledError
        await checked(engine)

    monkeypatch.setattr(AnalyticalEngine, "check_connection", check)
    connection.behavior = "wait"
    url, _, _ = await enqueue(personal_client)
    worker = settings.model_copy(update={"personal_ai_enabled": True})
    with anyio.fail_after(30):
        await run_worker(worker, once=True)
    run = await turn(personal_client, url)
    assert (run["status"], run["error"]) == (
        "failed",
        "Unexpected assistant error; no automatic retry",
    )
