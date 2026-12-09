from collections.abc import AsyncIterator
from typing import Any

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from sqlalchemy import text
from test_trigger_engine import evaluate, set_crates
from trigger_support import armed, high_value, save_trigger
from type_change_support import (
    BASE,
    SECRET,
    SECRET_SOURCE,
    approved,
    definition,
    hide_secret_shipment,
    shipping,
    with_property,
)

from harbor import trigger_engine
from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import ObjectRecord, SourceReference
from harbor.ontology_writes import Cause, create_objects
from harbor.store import load_workspace, save_workspace, save_workspace_with_ontology

pytestmark = pytest.mark.anyio
_ = shipping
INCOTERM = {"name": "incoterm", "label": "Incoterm", "kind": "text", "nullable": True}


@pytest.fixture
async def investigator(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, "investigator") as other:
        yield other


async def write(settings: Settings, action: Any) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await action(session)
    finally:
        await database.close()


async def hidden_shipment(settings: Settings, object_id: str, crates: int = 300) -> None:
    secret = SourceReference(
        evidence_id="E2",
        version=1,
        sha256=SECRET.sha256,
        locator=SECRET.locator,
        quote="HL-4 received 150 crates",
    )

    async def create(session: Any) -> None:
        await create_objects(
            session,
            [
                ObjectRecord(
                    id=object_id,
                    type_id="shipment",
                    name=f"HL {object_id}",
                    properties={"received_crates": crates},
                    source=secret,
                )
            ],
            Cause("informant", "import", f"batch-{object_id}", SECRET_SOURCE),
        )

    await write(settings, create)


async def hide_from_all_but_the_activator(settings: Settings) -> None:
    """HL-4 in the secret source, which the helper approver (the triggers' activator) reads too."""
    await hide_secret_shipment(settings)

    async def grant(session: Any) -> None:
        team = await org_fixture.approvers(session)
        assert team is not None
        await org_fixture.grant_source(session, team.id, SECRET_SOURCE)

    await write(settings, grant)


def entries(page: dict[str, Any]) -> list[Any]:
    return list(page["entries"])


async def test_cursors_never_repeat_so_they_say_nothing(
    shipping: None, investigator: httpx.AsyncClient
) -> None:
    first = (await investigator.get(f"{BASE}/changes")).json()["cursor"]
    second = (await investigator.get(f"{BASE}/changes")).json()["cursor"]
    assert first != second
    again = (await investigator.get(f"{BASE}/changes?after={first}")).json()
    assert again["entries"] == []
    assert again["cursor"] not in {first, second}


async def test_a_hidden_firing_leaves_the_uncleared_feed_and_list_unchanged(
    shipping: None,
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    settings: Settings,
) -> None:
    await hide_from_all_but_the_activator(settings)
    trigger = await armed(client)
    start = (await investigator.get(f"{BASE}/changes")).json()["cursor"]
    listed = (await investigator.get(f"{BASE}/triggers")).json()[0]
    before = entries((await investigator.get(f"{BASE}/changes?after={start}")).json())
    await hidden_shipment(settings, "S5")
    assert await evaluate(settings) == 1
    after = entries((await investigator.get(f"{BASE}/changes?after={start}")).json())
    assert after == before
    assert (await investigator.get(f"{BASE}/triggers")).json()[0] == listed
    assert (await investigator.get(f"{BASE}/triggers/{trigger}/firings")).json() == []
    assert (await client.get(f"{BASE}/triggers")).json()[0]["last_fired_at"] is not None


async def test_a_hidden_merge_adds_no_entry_for_uncleared_members(
    shipping: None, investigator: httpx.AsyncClient, settings: Settings
) -> None:
    await hide_secret_shipment(settings)
    start = (await investigator.get(f"{BASE}/changes")).json()["cursor"]

    async def merge(session: Any) -> None:
        workspace = await load_workspace(session, locked=True)
        await save_workspace(session, workspace.model_copy(update={"merges": {"S4": "S1"}}))

    await write(settings, merge)
    assert entries((await investigator.get(f"{BASE}/changes?after={start}")).json()) == []


async def test_notes_still_reach_every_member(
    shipping: None, client: httpx.AsyncClient, investigator: httpx.AsyncClient, settings: Settings
) -> None:
    await hide_secret_shipment(settings)
    start = (await investigator.get(f"{BASE}/changes")).json()["cursor"]
    assert (await client.post(f"{BASE}/notes", json={"body": "Shared note"})).status_code < 300
    page = entries((await investigator.get(f"{BASE}/changes?after={start}")).json())
    assert [e["topics"] for e in page] == [["workspace"]]


async def test_the_firing_log_hides_floods_and_hidden_proposals(
    shipping: None,
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    settings: Settings,
) -> None:
    await hide_from_all_but_the_activator(settings)
    trigger = await armed(client)

    async def bulk(session: Any) -> None:
        await create_objects(
            session,
            [
                ObjectRecord(
                    id=f"B{n}",
                    type_id="shipment",
                    name=f"Bulk {n}",
                    properties={"received_crates": 200},
                    source=SourceReference(
                        evidence_id="E2",
                        version=1,
                        sha256=SECRET.sha256,
                        locator=SECRET.locator,
                        quote="HL-4 received 150 crates",
                    ),
                )
                for n in range(30)
            ],
            Cause("informant", "import", "batch-bulk", SECRET_SOURCE),
        )

    await write(settings, bulk)
    await evaluate(settings)
    developer = (await client.get(f"{BASE}/triggers/{trigger}/firings")).json()
    assert any(f["detail"] == "Paused: too many firings" for f in developer)
    assert (await investigator.get(f"{BASE}/triggers/{trigger}/firings")).json() == []


async def test_a_failing_trigger_pauses_without_blocking_the_rest(
    shipping: None,
    client: httpx.AsyncClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await armed(client)
    second = high_value(id="second_flag", label="Second flag")
    assert (await save_trigger(client, second, "second-0001")).status_code == 201
    activated = await client.post(
        f"{BASE}/triggers/second_flag/activation",
        json={"request_id": "second-on", "version": 1, "expected_active_version": None},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert activated.status_code == 200, activated.text
    real = trigger_engine.submit_proposal

    async def broken(session: Any, **kwargs: Any) -> Any:
        if kwargs["origin"].trigger_id == "flag_high_value":
            raise RuntimeError("unexpected")
        return await real(session, **kwargs)

    monkeypatch.setattr(trigger_engine, "submit_proposal", broken)
    await set_crates(settings, "S1", 150)
    assert await evaluate(settings) == 1
    listed = (await client.get(f"{BASE}/triggers")).json()
    states = {e["definition"]["id"]: (e["status"], e["paused_reason"]) for e in listed}
    assert states == {
        "flag_high_value": ("paused", "effect-failed"),
        "second_flag": ("active", None),
    }


async def test_migrations_and_seeds_are_never_evaluated(
    shipping: None, client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await armed(client)
    seen: list[int] = []
    real = trigger_engine.candidates_for

    async def spy(session: Any, definition: Any, visibility: Any, change: Any) -> Any:
        seen.append(change.seq)
        return await real(session, definition, visibility, change)

    monkeypatch.setattr(trigger_engine, "candidates_for", spy)
    database = Database(settings)
    try:
        async with database.sessions() as session:
            head = await session.scalar(text("SELECT seq FROM change_heads WHERE id = 1"))
    finally:
        await database.close()
    await approved(client, after=definition(properties=[*with_property(0), INCOTERM]))
    assert await evaluate(settings) == 0
    database = Database(settings)
    try:
        async with database.sessions() as session:
            migration = list(
                await session.scalars(
                    text("SELECT seq FROM change_sets WHERE seq > :h AND 'types' = ANY(topics)"),
                    {"h": head},
                )
            )
    finally:
        await database.close()
    assert migration and not set(migration) & set(seen)


async def test_a_failing_pass_never_pauses_a_deactivated_trigger(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    trigger = await armed(client)
    off = await client.post(
        f"{BASE}/triggers/{trigger}/activation",
        json={"request_id": "flag-off", "version": None, "expected_active_version": 1},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert off.status_code == 200, off.text
    await write(settings, lambda session: trigger_engine.fail(session, trigger))
    listed = (await client.get(f"{BASE}/triggers")).json()[0]
    assert (listed["status"], listed["paused_reason"]) == ("inactive", None)


async def test_seeds_record_their_own_cause(shipping: None, settings: Settings) -> None:
    async def reseed(session: Any) -> None:
        workspace = await load_workspace(session, locked=True)
        await save_workspace_with_ontology(
            session,
            workspace.model_copy(update={"notes": []}),
            Cause("worker", "seed", "seed-job"),
        )

    await write(settings, reseed)
    database = Database(settings)
    try:
        async with database.sessions() as session:
            cause = await session.scalar(
                text("SELECT cause_kind FROM change_sets ORDER BY seq DESC LIMIT 1")
            )
    finally:
        await database.close()
    assert cause == "seed"
