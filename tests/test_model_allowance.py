import anyio
import httpx
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import select
from test_personal_workflow import TestConnection, enqueue
from test_personal_workflow import connection as connection
from test_personal_workflow import personal_client as personal_client

from harbor.config import Settings
from harbor.database import Database, UsageRow, now
from harbor.inference import Inference, InferenceUnavailable, RetrievalPlan
from harbor.model_allowance import reserve_model_call
from harbor.worker import run_worker


@pytest.mark.parametrize("value", ["unlimited", "0", "20", "100"])
def test_allowance_parses_explicit_environment_modes(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    # Given an explicit application allowance, not a provider quota.
    monkeypatch.setenv("HARBOR_DAILY_MODEL_CALLS", value)
    # When the environment is parsed.
    settings = Settings(_env_file=None)
    # Then unlimited is explicit and numeric modes retain their meanings.
    assert str(settings.daily_model_calls) == value


@pytest.mark.parametrize("value", ["-1", "101", "disabled", "infinity"])
def test_allowance_rejects_invalid_environment_modes(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("HARBOR_DAILY_MODEL_CALLS", value)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_allowance_default_remains_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HARBOR_DAILY_MODEL_CALLS", raising=False)
    assert Settings(_env_file=None).daily_model_calls == 20


@pytest.mark.anyio
async def test_unlimited_preserves_atomic_accounting_above_numeric_caps(settings: Settings) -> None:
    config = Settings.model_validate({**settings.model_dump(), "daily_model_calls": "unlimited"})
    database = Database(config)
    try:
        # Given earlier usage already above both the default and maximum numeric cap.
        async with database.sessions.begin() as session:
            session.add(UsageRow(day=now().date().isoformat(), calls=200))
        # When concurrent reservations are made with unlimited development allowance.
        async with anyio.create_task_group() as group:
            for _ in range(8):
                group.start_soon(reserve_model_call, config, database.sessions)
        # Then all reservations are recorded without resetting prior usage.
        async with database.sessions() as session:
            assert await session.scalar(select(UsageRow.calls)) == 208
    finally:
        await database.close()


@pytest.mark.anyio
@pytest.mark.parametrize("status", [200, 429])
async def test_hosted_inference_above_cap_preserves_provider_limits(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    config = Settings.model_validate(
        {
            **settings.model_dump(),
            "daily_model_calls": "unlimited",
            "ai_provider": "nvidia",
            "nvidia_api_key": SecretStr("synthetic-test-key"),
            "nvidia_free_plan_confirmed": True,
        }
    )
    calls: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            status,
            json={"choices": [{"message": {"content": '{"queries":["shipment"]}'}}]},
        )

    original_client = httpx.AsyncClient
    monkeypatch.setattr(
        "harbor.inference.httpx.AsyncClient",
        lambda **_: original_client(transport=httpx.MockTransport(respond)),
    )
    database = Database(config)
    try:
        # Given above-cap usage and a scripted hosted provider, without real network access.
        async with database.sessions.begin() as session:
            session.add(UsageRow(day=now().date().isoformat(), calls=200))
        # When generation is requested, provider failure must still stop without retry.
        if status == 200:
            result = await Inference(config, database.sessions).generate("question", RetrievalPlan)
            assert result.queries == ["shipment"]
        else:
            with pytest.raises(InferenceUnavailable):
                await Inference(config, database.sessions).generate("question", RetrievalPlan)
        # Then either outcome counts exactly one request and keeps prior usage.
        assert len(calls) == 1
        async with database.sessions() as session:
            assert await session.scalar(select(UsageRow.calls)) == 201
    finally:
        await database.close()


@pytest.mark.anyio
async def test_unlimited_daily_allowance_keeps_personal_turn_bounded(
    personal_client: httpx.AsyncClient, settings: Settings, connection: TestConnection
) -> None:
    # Given unlimited daily allowance and a provider requesting a continuous tool loop.
    config = Settings.model_validate(
        {**settings.model_dump(), "daily_model_calls": "unlimited", "personal_ai_enabled": True}
    )
    connection.behavior = "loop"
    url, _, _ = await enqueue(personal_client)
    # When the persistent worker processes the turn.
    await run_worker(config, once=True)
    # Then the per-turn dispatch bound still stops it without publishing an answer.
    result = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert result["status"] == "failed" and result["analytical_result"] is None
    assert connection.calls == 4


@pytest.mark.anyio
@pytest.mark.parametrize("limit", [0, 1, 20, 100])
async def test_numeric_allowance_still_blocks_without_recording_denied_calls(
    settings: Settings, limit: int
) -> None:
    config = settings.model_copy(update={"daily_model_calls": limit})
    database = Database(config)
    try:
        # Given a bounded allowance already fully consumed, including disabled zero.
        async with database.sessions.begin() as session:
            session.add(UsageRow(day=now().date().isoformat(), calls=limit))
        # When another reservation is attempted, it is denied.
        with pytest.raises(InferenceUnavailable):
            await reserve_model_call(config, database.sessions)
        # Then denied requests do not change the ledger.
        async with database.sessions() as session:
            assert await session.scalar(select(UsageRow.calls)) == limit
    finally:
        await database.close()


@pytest.mark.anyio
async def test_personal_turn_completes_above_daily_cap_in_unlimited_mode(
    personal_client: httpx.AsyncClient, settings: Settings, connection: TestConnection
) -> None:
    config = Settings.model_validate(
        {**settings.model_dump(), "daily_model_calls": "unlimited", "personal_ai_enabled": True}
    )
    database = Database(config)
    try:
        # Given a real persisted queue and a wire-level scripted provider, without paid inference.
        async with database.sessions.begin() as session:
            session.add(UsageRow(day=now().date().isoformat(), calls=200))
        url, _, _ = await enqueue(personal_client)
        # When the worker processes a turn above the former daily cap.
        await run_worker(config, once=True)
        # Then the HTTP surface returns a completed, source-backed turn and counted requests.
        result = (await personal_client.get(url)).json()["turns"][0]["run"]
        assert result["status"] == "completed", result
        assert result["analytical_result"]["references"][0]["kind"] == "evidence"
        assert connection.calls == 2
        async with database.sessions() as session:
            assert await session.scalar(select(UsageRow.calls)) == 202
    finally:
        await database.close()
