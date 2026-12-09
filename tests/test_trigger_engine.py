from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import anyio
import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from sqlalchemy import select, text, update
from trigger_support import activate_action, activate_trigger, armed, high_value, save_trigger
from type_change_support import (
    BASE,
    SECRET,
    SECRET_SOURCE,
    approved,
    definition,
    hide_secret_shipment,
    quote,
    shipping,
    with_property,
)

from harbor import trigger_engine
from harbor.change_feed import restart_feeds
from harbor.change_rows import ChangeHeadRow
from harbor.config import Settings
from harbor.database import Database
from harbor.maintenance import export_backup
from harbor.ontology_contracts import LinkRecord, ObjectRecord, PropertyAssertion, SourceReference
from harbor.ontology_writes import (
    Cause,
    add_assertions,
    add_links,
    create_objects,
    get_object,
    pin_value,
)
from harbor.trigger_engine import evaluate_triggers, fail
from harbor.trigger_rows import TriggerActivationRow, TriggerStateRow

pytestmark = pytest.mark.anyio
_ = shipping
CHANGE = Cause("local-developer", "proposal", "p-change")
CITED_FOLLOW_UP: dict[str, Any] = {
    "id": "cited_follow_up",
    "label": "Cited follow-up",
    "parameters": [{"name": "note", "label": "Note", "kind": "text"}],
    "edits": [{"op": "create_object", "type": "shipment", "name": "$note"}],
    "evidence": {"min_sources": 1, "quote_required": False},
}


@pytest.fixture
async def investigator(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, "investigator") as other:
        yield other


async def evaluate(settings: Settings) -> int:
    database = Database(settings)
    try:
        return await evaluate_triggers(database.sessions)
    finally:
        await database.close()


async def write(settings: Settings, action: Any) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await action(session)
    finally:
        await database.close()


async def set_crates(settings: Settings, object_id: str, crates: int) -> None:
    async def change(session: Any) -> None:
        recount = PropertyAssertion(
            id=f"{object_id}:received:{uuid4()}",
            object_id=object_id,
            property_name="received_crates",
            value=crates,
        )
        await add_assertions(session, [recount], CHANGE)
        current = await get_object(session, object_id)
        assert current is not None
        if "received_crates" in current.pinned:
            # A pinned value stays displayed until the new value is pinned in its place
            await pin_value(session, object_id, recount.id, current.version, CHANGE)

    await write(settings, change)


async def firings(client: httpx.AsyncClient, trigger_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{BASE}/triggers/{trigger_id}/firings")
    assert response.status_code == 200, response.text
    return list(response.json())


async def status(client: httpx.AsyncClient, trigger_id: str) -> tuple[str, str | None]:
    entry = next(
        e
        for e in (await client.get(f"{BASE}/triggers")).json()
        if e["definition"]["id"] == trigger_id
    )
    return entry["status"], entry["paused_reason"]


async def test_a_shipment_entering_the_set_raises_one_task(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given an active trigger on shipments with at least 100 received crates
    trigger = await armed(client)
    # When S1 rises from 92 to 150 crates
    await set_crates(settings, "S1", 150)
    assert await evaluate(settings) == 1
    # Then one firing approved an automatic task drafted for the activating approver
    [fired] = await firings(client, trigger)
    assert (fired["object_id"], fired["outcome"]) == ("S1", "approved")
    listed = (await client.get(f"{BASE}/triggers")).json()[0]
    assert listed["last_fired_at"] == fired["at"]
    workspace = (await client.get(f"{BASE}/workspace")).json()
    proposal = next(p for p in workspace["proposals"] if p["id"] == fired["proposal_id"])
    assert proposal["origin"]["trigger_id"] == trigger
    assert proposal["origin"]["on_behalf_of"] == org_fixture.APPROVER
    assert [t["title"] for t in workspace["tasks"]] == ["Review the flagged shipment"]
    # And nothing fires again, for a repeat run, an unrelated change or a replayed change set
    assert await evaluate(settings) == 0
    await set_crates(settings, "S3", 5)
    assert await evaluate(settings) == 0
    await write(settings, lambda s: s.execute(update(TriggerStateRow).values(cursor_seq=0)))
    assert await evaluate(settings) == 0
    assert len(await firings(client, trigger)) == 1


async def test_a_watched_property_change_drafts_a_reviewed_proposal(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    watched = high_value(
        id="crate_counts",
        watch={"kind": "base", "types": ["shipment"]},
        condition={"kind": "property_changed", "properties": ["received_crates"]},
        effect={"action": "create_task", "title": "Recheck the crate count", "parameters": {}},
    )
    trigger = await armed(client, watched)
    await set_crates(settings, "S2", 141)
    assert await evaluate(settings) == 1
    [fired] = await firings(client, trigger)
    assert fired["outcome"] == "proposed"
    proposal = next(
        p
        for p in (await client.get(f"{BASE}/workspace")).json()["proposals"]
        if p["id"] == fired["proposal_id"]
    )
    assert proposal["status"] == "pending" and proposal["origin"]["trigger_id"] == trigger


async def test_a_new_link_fires_and_cites_its_source(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    links = high_value(
        id="new_employment",
        watch={"kind": "base", "types": ["person"]},
        condition={"kind": "link_created", "link_type": "employed"},
        effect={
            "action": "retire_link",
            "title": "Check the new employment",
            "parameters": {"link": "$link", "reason": "Needs a second source"},
            "cite_source": True,
        },
    )
    trigger = await armed(client, links)
    cited = quote("Northwind shipped both")
    bare = LinkRecord(
        id="L3", type_id="employed", source_id="P1", target_id="O1", evidence_ids=["E1"]
    )

    async def link(session: Any) -> None:
        await add_links(
            session,
            [bare.model_copy(update={"id": "L2", "source": cited}), bare],
            CHANGE,
        )

    await write(settings, link)
    assert await evaluate(settings) == 1
    found = {f["link_id"]: f for f in await firings(client, trigger)}
    assert found["L2"]["outcome"] == "proposed"
    assert (found["L3"]["outcome"], found["L3"]["detail"]) == ("skipped", "No source to cite")
    proposal = next(
        p
        for p in (await client.get(f"{BASE}/workspace")).json()["proposals"]
        if p["id"] == found["L2"]["proposal_id"]
    )
    assert proposal["evidence_ids"] == ["E1"] and proposal["citation"]["quote"] == cited.quote


async def test_migrations_rebaseline_without_firing(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    trigger = await armed(client)
    await approved(
        client,
        after=definition(
            properties=[
                *with_property(0),
                {"name": "incoterm", "label": "Incoterm", "kind": "text", "nullable": True},
            ]
        ),
    )
    assert await evaluate(settings) == 0
    assert await firings(client, trigger) == []
    assert await status(client, trigger) == ("active", None)


async def test_a_flood_pauses_the_trigger(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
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
                )
                for n in range(30)
            ],
            Cause("importer", "import", "batch-1"),
        )

    await write(settings, bulk)
    assert await evaluate(settings) == 0
    assert await status(client, trigger) == ("paused", "flood")
    [skipped] = await firings(client, trigger)
    assert (skipped["outcome"], skipped["detail"]) == ("skipped", "Paused: too many firings")


async def test_an_activator_whose_team_can_no_longer_approve_pauses_the_trigger(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a trigger the approver activated and a shipment entering its set
    trigger = await armed(client)
    await set_crates(settings, "S1", 150)
    before = (await client.get(f"{BASE}/workspace")).json()["proposals"]
    # When the approver moves to a read-only Team that still reads every source
    await write(settings, lambda s: org_fixture.add_member(s, org_fixture.APPROVER, "investigator"))
    # Then the trigger fires nothing and pauses because its effect can't be approved
    assert await evaluate(settings) == 0
    assert await status(client, trigger) == ("paused", "effect-failed")
    assert (await client.get(f"{BASE}/workspace")).json()["proposals"] == before


async def test_retiring_a_watched_property_pauses_the_trigger(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    trigger = await armed(client)
    await approved(client, after=definition(properties=with_property(3, deprecated=True)))
    await set_crates(settings, "S1", 150)
    assert await evaluate(settings) == 0
    assert await status(client, trigger) == ("paused", "definition-invalid")


async def test_hidden_firings_stay_hidden_from_uncleared_members(
    shipping: None,
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    settings: Settings,
) -> None:
    await hide_secret_shipment(settings)
    # The activating approver reads the secret source; the investigator does not

    async def clear_approver(session: Any) -> None:
        approvers = await org_fixture.approvers(session)
        assert approvers is not None
        await org_fixture.grant_source(session, approvers.id, SECRET_SOURCE)

    await write(settings, clear_approver)
    proposer_team: list[str] = []

    async def approvers_team(session: Any) -> None:
        approvers = await org_fixture.approvers(session)
        assert approvers is not None
        proposer_team.append(approvers.id)

    await write(settings, approvers_team)
    trigger = await armed(client)
    secret = SourceReference(
        evidence_id="E2",
        version=1,
        sha256=SECRET.sha256,
        locator=SECRET.locator,
        quote="HL-4 received 150 crates",
    )

    async def hidden(session: Any) -> None:
        await create_objects(
            session,
            [
                ObjectRecord(
                    id="S5",
                    type_id="shipment",
                    name="HL-5",
                    properties={"received_crates": 300},
                    source=secret,
                )
            ],
            Cause("informant", "import", "batch-secret", SECRET_SOURCE),
        )

    await write(settings, hidden)
    assert await evaluate(settings) == 1
    [fired] = await firings(client, trigger)
    assert fired["object_id"] == "S5"
    assert await firings(investigator, trigger) == []
    seen = (await investigator.get(f"{BASE}/workspace")).json()
    assert fired["proposal_id"] not in {p["id"] for p in seen["proposals"]}
    # And the task its proposal created follows the proposer's Team (D-5) and names nothing of S5
    assert [(t["title"], t["data_source_id"]) for t in seen["tasks"]] == [
        ("Review the flagged shipment", *proposer_team)
    ]
    assert "S5" not in str(seen) and "HL-5" not in str(seen)


async def test_concurrent_evaluations_fire_once(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    trigger = await armed(client)
    await set_crates(settings, "S1", 150)
    results: list[int] = []

    async def run() -> None:
        results.append(await evaluate(settings))

    async with anyio.create_task_group() as group:
        group.start_soon(run)
        group.start_soon(run)
    assert sorted(results) == [0, 1]
    assert len(await firings(client, trigger)) == 1


async def test_saving_and_activating_needs_the_effect_to_fit(
    shipping: None, client: httpx.AsyncClient
) -> None:
    # Given an armed trigger and a custom graph action that requires a cited source
    await armed(client)
    await activate_action(client, CITED_FOLLOW_UP)
    # When a trigger proposes the proof-less built-in, or the custom action without its source
    graph = high_value(
        id="graph_effect",
        effect={
            "action": "create_object",
            "title": "Record a follow-up",
            "parameters": {"object_type": "shipment", "name": "Follow-up"},
        },
    )
    saved = await save_trigger(client, graph, "graph-0001")
    cited = high_value(
        id="cited_effect",
        effect={
            "action": "cited_follow_up",
            "title": "Record a cited follow-up",
            "parameters": {"note": "Follow-up"},
        },
    )
    refused = await save_trigger(client, cited, "cited-0001")
    # Then the built-in fits, the custom action needs the change's source, and nothing is saved
    assert saved.status_code == 201, saved.text
    assert refused.status_code == 422
    assert refused.json()["detail"] == {
        "path": "definition.effect.cite_source",
        "message": "This action needs evidence; cite the change's source",
    }
    assert (await activate_trigger(client, "cited_effect", 1, None, "cited-on")).status_code == 404


async def test_a_failure_records_a_change_only_when_it_pauses_the_trigger(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    async def head() -> int:
        database = Database(settings)
        try:
            async with database.sessions() as session:
                return int(
                    await session.scalar(select(ChangeHeadRow.seq).where(ChangeHeadRow.id == 1))
                    or 0
                )
        finally:
            await database.close()

    trigger = await armed(client)
    before = await head()
    await write(settings, lambda s: fail(s, trigger))
    assert await head() == before + 1
    assert await status(client, trigger) == ("paused", "effect-failed")
    # A second failure finds the trigger already paused, so it changes nothing
    await write(settings, lambda s: fail(s, trigger))
    assert await head() == before + 1
    assert await status(client, trigger) == ("paused", "effect-failed")


def raising(state: str) -> Any:
    async def effect(session: Any, **_: Any) -> Any:
        await session.execute(
            text(f"DO $$ BEGIN RAISE EXCEPTION 'injected' USING ERRCODE = '{state}'; END $$")
        )

    return effect


@pytest.mark.parametrize("state", ["40001", "40P01", "55P03", "57014", "57P01"])
async def test_a_transient_database_error_leaves_the_trigger_to_retry(
    shipping: None,
    client: httpx.AsyncClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
) -> None:
    # Given an armed trigger whose effect hits a serialization, deadlock, lock or shutdown error
    trigger = await armed(client)
    await set_crates(settings, "S1", 150)
    real = trigger_engine.submit_proposal
    monkeypatch.setattr(trigger_engine, "submit_proposal", raising(state))
    # When the worker evaluates, nothing fires and the trigger stays active
    assert await evaluate(settings) == 0
    assert await status(client, trigger) == ("active", None)
    assert await firings(client, trigger) == []
    # Then the next pass retries the same change and fires once
    monkeypatch.setattr(trigger_engine, "submit_proposal", real)
    assert await evaluate(settings) == 1
    assert [f["object_id"] for f in await firings(client, trigger)] == ["S1"]


@pytest.mark.parametrize("state", ["22012", "23505", "42P01", "P0001"])
async def test_a_lasting_database_error_pauses_the_trigger(
    shipping: None,
    client: httpx.AsyncClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    state: str,
) -> None:
    # Given an armed trigger whose effect hits a data, integrity, schema or raised error
    trigger = await armed(client)
    await set_crates(settings, "S1", 150)
    monkeypatch.setattr(trigger_engine, "submit_proposal", raising(state))
    # When the worker evaluates, the trigger pauses instead of retrying every pass
    assert await evaluate(settings) == 0
    assert await status(client, trigger) == ("paused", "effect-failed")
    assert await evaluate(settings) == 0
    assert await firings(client, trigger) == []


async def test_a_restarted_feed_stands_the_trigger_down_consistently(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    trigger = await armed(client)
    await write(settings, lambda s: restart_feeds(s))
    await set_crates(settings, "S1", 150)
    assert await evaluate(settings) == 0
    assert await status(client, trigger) == ("inactive", None)
    database = Database(settings)
    try:
        async with database.sessions() as session:
            log = list(
                await session.execute(
                    select(TriggerActivationRow.version, TriggerActivationRow.actor).order_by(
                        TriggerActivationRow.seq
                    )
                )
            )
    finally:
        await database.close()
    assert [tuple(r) for r in log] == [(1, org_fixture.APPROVER), (None, "system")]
    await export_backup(settings, settings.data_dir / "after-restart.json")
