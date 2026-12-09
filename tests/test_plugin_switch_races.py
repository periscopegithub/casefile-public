from functools import partial

import anyio
import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from test_organisation_ai import ask, turn
from test_organisation_ai import org as org
from test_personal_workflow import TestConnection
from test_personal_workflow import connection as connection
from test_plugin_switch_runtime import BASE, change

from harbor import plugin_switches
from harbor.assistant.composition import switch_state
from harbor.assistant.runtime import ACCEPTED_PROMPT_VERSION, Assistant
from harbor.config import Settings
from harbor.database import Database
from harbor.plugin_switch_contracts import PluginSwitchState
from harbor.schemas import Workspace
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio


async def test_get_holds_shared_lock_for_one_controls_and_description_snapshot(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config, clients = org
    captured, release = anyio.Event(), anyio.Event()
    reads: list[httpx.Response] = []

    async def paused(session: AsyncSession, baseline: Assistant) -> PluginSwitchState:
        state = await switch_state(session, baseline)
        captured.set()
        await release.wait()
        return state

    async def read() -> None:
        reads.append(await clients["admin"].get(BASE))

    monkeypatch.setattr(plugin_switches, "switch_state", paused)
    database = Database(config)
    try:
        with anyio.fail_after(5):
            async with anyio.create_task_group() as group:
                group.start_soon(read)
                await captured.wait()
                async with database.sessions.begin() as session:
                    acquired = await session.scalar(
                        text(
                            "SELECT pg_try_advisory_xact_lock(hashtext(current_schema()), "
                            "hashtext('assistant-plugin-switches'))"
                        )
                    )
                    assert acquired is False
                release.set()
        assert reads[0].json()["controls"]["revision"] == 0
        assert reads[0].json()["prompt_version"] == ACCEPTED_PROMPT_VERSION
    finally:
        await database.close()


async def test_two_administrators_with_one_revision_have_only_one_winner(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
) -> None:
    _, clients = org
    client = clients["admin"]
    controls = (await client.get(BASE)).json()["controls"]
    responses: list[httpx.Response] = []

    async def attempt(identifier: str) -> None:
        responses.append(
            await client.post(
                BASE + "/switch",
                json={
                    "id": identifier,
                    "enabled": False,
                    "expected_scope": controls["scope"],
                    "expected_revision": 0,
                },
            )
        )

    with anyio.fail_after(5):
        async with anyio.create_task_group() as group:
            group.start_soon(attempt, "tool-search-evidence")
            group.start_soon(attempt, "context-pinned-runs")

    assert sorted(response.status_code for response in responses) == [200, 409]
    assert (await client.get(BASE)).json()["controls"]["revision"] == 1
    assert len((await client.get("/api/personal-ai/admin/events")).json()) == 1


async def test_queue_acquires_shared_switch_lock_before_locking_the_workspace(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from harbor import chat_routes

    config, clients = org
    database = Database(config)
    original = chat_routes.load_workspace
    observed: list[bool] = []

    async def load(
        session: AsyncSession, *, locked: bool = False, ontology: bool = True
    ) -> Workspace:
        if locked:
            async with database.sessions.begin() as other:
                observed.append(
                    bool(
                        await other.scalar(
                            text(
                                "SELECT pg_try_advisory_xact_lock(hashtext(current_schema()), "
                                "hashtext('assistant-plugin-switches'))"
                            )
                        )
                    )
                )
        return await original(session, locked=locked, ontology=ontology)

    monkeypatch.setattr(chat_routes, "load_workspace", load)
    try:
        await ask(clients["investigator"])
        assert observed[-1] is False
    finally:
        await database.close()


async def test_switch_while_provider_is_running_does_not_wait_for_network(
    org: tuple[Settings, dict[str, httpx.AsyncClient]],
    connection: TestConnection,
) -> None:
    config, clients = org
    connection.behavior = "wait"
    url, _ = await ask(clients["investigator"])

    with anyio.fail_after(5):
        async with anyio.create_task_group() as group:
            group.start_soon(partial(run_worker, config, once=True))
            await connection.started.wait()
            response = await change(clients["admin"], "tool-case-timeline", False)
            assert response.status_code == 200

    saved = await turn(clients["investigator"], url)
    assert saved["status"] == "cancelled"
    assert "assistant plugins" in saved["error"]
