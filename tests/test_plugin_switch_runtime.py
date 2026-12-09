import httpx
import pytest
from pydantic import SecretStr
from test_organisation_ai import ask, turn
from test_organisation_ai import org as org
from test_personal_workflow import TestConnection
from test_personal_workflow import connection as connection

from harbor.analytical_engine import AnalyticalEngine
from harbor.analytical_state import read_trace
from harbor.assistant.composition import baseline_scope, effective_assistant
from harbor.assistant.runtime import assistant_for
from harbor.config import Settings
from harbor.database import Database
from harbor.inference import InferenceUnavailable
from harbor.jobs import claim_job
from harbor.plugin_switch_contracts import PluginSwitchState
from harbor.plugin_switch_rows import PluginSwitchRow
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
BASE = "/api/personal-ai/plugins"


async def change(client: httpx.AsyncClient, identifier: str, enabled: bool) -> httpx.Response:
    controls = (await client.get(BASE)).json()["controls"]
    return await client.post(
        BASE + "/switch",
        json={
            "id": identifier,
            "enabled": enabled,
            "expected_scope": controls["scope"],
            "expected_revision": controls["revision"],
        },
    )


async def test_api_and_worker_use_the_fresh_switched_composition(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
) -> None:
    config, clients = org
    switched = await change(clients["admin"], "tool-case-timeline", False)
    assert switched.status_code == 200

    url, _ = await ask(clients["investigator"])
    queued = await turn(clients["investigator"], url)
    await run_worker(config, once=True)

    assert queued["prompt_version"] == switched.json()["prompt_version"]
    result = await turn(clients["investigator"], url)
    assert result["status"] == "completed", result["error"]
    assert connection.calls > 0


async def test_card_route_follows_fresh_switches_without_restarting_the_app(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    _, clients = org
    client = clients["admin"]
    assert (await client.get("/api/assistant/cards/tool-search-evidence")).status_code == 200

    switched = await change(client, "tool-search-evidence", False)

    assert switched.status_code == 200
    assert (await client.get("/api/assistant/cards/tool-search-evidence")).status_code == 404
    assert (await change(client, "tool-case-timeline", False)).status_code == 200
    assert (await client.get("/api/assistant/cards/tool-case-timeline")).status_code == 404


async def persisted_switch(
    config: Settings, *, scope: str | None = None, overrides: dict[str, bool] | None = None
) -> None:
    database = Database(config)
    state = PluginSwitchState(
        scope=scope or baseline_scope(assistant_for(config)),
        revision=1,
        overrides=overrides if overrides is not None else {"tool-case-timeline": False},
    )
    try:
        async with database.sessions.begin() as session:
            session.add(
                PluginSwitchRow(
                    scope=state.scope,
                    revision=state.revision,
                    overrides_json=state.model_dump_json(),
                )
            )
    finally:
        await database.close()


async def test_existing_queued_fingerprint_guard_still_refuses_stale_questions(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
) -> None:
    config, clients = org
    url, _ = await ask(clients["investigator"])
    await persisted_switch(config)

    await run_worker(config, once=True)

    result = await turn(clients["investigator"], url)
    assert result["status"] == "failed"
    assert "assistant profile changed" in result["error"]
    assert connection.calls == 0


@pytest.mark.parametrize("dispatch", [1, 2])
async def test_each_dispatch_rechecks_composition_after_token_acquisition(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
    dispatch: int,
) -> None:
    config, clients = org
    original = connection.access_token

    async def token(expected_generation: str | None = None) -> SecretStr:
        value = await original(expected_generation)
        if connection.calls == dispatch - 1:
            await persisted_switch(config)
        return value

    monkeypatch.setattr(connection, "access_token", token)
    await ask(clients["investigator"])
    database = Database(config)
    try:
        job = await claim_job(database.sessions, config)
        assert job is not None
        async with database.sessions() as session:
            trace = await read_trace(session, job)
            assistant = await effective_assistant(session, config)
        engine = AnalyticalEngine(database, config, job, trace, connection, assistant)
        with pytest.raises(InferenceUnavailable, match="assistant profile changed"):
            await engine.run()
        assert connection.calls == dispatch - 1
    finally:
        await database.close()


async def test_overrides_from_another_baseline_are_dormant(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    config, clients = org
    before = (await clients["admin"].get(BASE)).json()
    await persisted_switch(config, scope="0" * 64)
    before["controls"]["saved_switches_out_of_scope"] = True
    assert (await clients["admin"].get(BASE)).json() == before


async def test_restored_ineligible_overrides_never_apply_or_block_an_eligible_switch(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    config, clients = org
    client = clients["admin"]
    before = (await client.get(BASE)).json()
    await persisted_switch(
        config,
        overrides={
            "assistant-core": False,
            "model-personal-chatgpt": False,
            "unknown-row": True,
        },
    )
    before["controls"]["revision"] = 1
    assert (await client.get(BASE)).json() == before

    switched = await change(client, "tool-case-timeline", False)

    assert switched.status_code == 200
    assert switched.json()["controls"]["revision"] == 2
    assert "case_timeline" not in switched.json()["tools"]
