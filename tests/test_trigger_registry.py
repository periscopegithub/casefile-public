from collections.abc import AsyncIterator, Callable

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from trigger_support import activate_action, activate_trigger, high_value, save_trigger
from type_change_support import BASE, hide_secret_shipment, shipping

from harbor.config import Settings
from harbor.database import Database
from harbor.org_rules import CANNOT_READ_ALL, HIGHER_TEAM_ONLY, NO_TEAM, SAME_PERSON

pytestmark = pytest.mark.anyio
_ = shipping


@pytest.fixture
async def investigator(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, "investigator") as other:
        yield other


async def rows(settings: Settings, sql: str, **params: object) -> list[tuple]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return [tuple(r) for r in await session.execute(text(sql), params)]
    finally:
        await database.close()


async def test_versions_are_numbered_and_replayed(
    shipping: None, client: httpx.AsyncClient
) -> None:
    await activate_action(client)
    first = await save_trigger(client, high_value(), "trigger-0001")
    assert first.status_code == 201, first.text
    assert first.json()["version"] == 1
    replay = await save_trigger(client, high_value(), "trigger-0001")
    assert replay.json()["version"] == 1
    second = await save_trigger(client, high_value(max_per_hour=10), "trigger-0002")
    assert second.json()["version"] == 2
    conflict = await save_trigger(client, high_value(max_per_hour=5), "trigger-0001")
    assert conflict.status_code == 409
    listed = (await client.get(f"{BASE}/triggers")).json()
    assert [(e["definition"]["id"], e["status"], e["latest_version"]) for e in listed] == [
        ("flag_high_value", "inactive", 2)
    ]


async def test_invalid_definitions_name_the_field(
    shipping: None, client: httpx.AsyncClient
) -> None:
    await activate_action(client)
    around = high_value(watch={"kind": "around", "of": {"kind": "base", "types": ["shipment"]}})
    refused = await save_trigger(client, around, "trigger-0001")
    assert refused.status_code == 422
    assert refused.json()["detail"] == {
        "path": "definition.watch",
        "message": "Triggers watch a base object set",
    }
    inactive = high_value(effect={"action": "nope_action", "title": "Task", "parameters": {}})
    assert (await save_trigger(client, inactive, "trigger-0002")).json()["detail"] == {
        "path": "definition.effect.action",
        "message": "Choose an active action type",
    }


async def test_only_approvers_activate_and_every_user_reads_triggers(
    settings: Settings,
    org: org_fixture.Org,
    shipping: None,
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given a trigger saved by an investigator
    await activate_action(client)
    saved = await save_trigger(investigator, high_value(), "trigger-0001")
    assert saved.status_code == 201, saved.text
    vic = client_as("vic")

    # When vic, whose Team is read-only, activates it and then lists the triggers
    refused = await activate_trigger(vic, "flag_high_value", 1, None, "trigger-on-1", headers=None)
    listed = await vic.get(f"{BASE}/triggers")

    # Then her activation is refused with the approval rule's sentence
    assert refused.status_code == 403
    assert refused.json() == {"detail": HIGHER_TEAM_ONLY}
    # And she reads the saved definition, still inactive, as its author does
    assert listed.status_code == 200, listed.text
    assert [(e["definition"], e["status"]) for e in listed.json()] == [(saved.json(), "inactive")]
    assert listed.json() == (await investigator.get(f"{BASE}/triggers")).json()


async def test_activation_baselines_members_without_firing(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a saved trigger watching shipments with at least 100 received crates
    await activate_action(client)
    assert (await save_trigger(client, high_value(), "trigger-0001")).status_code == 201
    # When the approver activates it
    activated = await activate_trigger(client, "flag_high_value", 1, None, "trigger-on-1")
    assert activated.status_code == 200, activated.text
    entry = activated.json()
    assert (entry["status"], entry["active_version"], entry["activated_by"]) == (
        "active",
        1,
        org_fixture.APPROVER,
    )
    # Then the current members are recorded and nothing fires
    assert await rows(settings, "SELECT object_id FROM trigger_members") == [("S2",)]
    assert await rows(settings, "SELECT count(*) FROM trigger_firings") == [(0,)]
    state = await rows(
        settings,
        "SELECT cursor_seq = (SELECT seq FROM change_heads WHERE id = 1) FROM trigger_states",
    )
    assert state == [(True,)]
    # And a stale activation is refused while a deactivation clears the members
    stale = await activate_trigger(client, "flag_high_value", None, None, "trigger-off-1")
    assert stale.status_code == 409
    assert stale.json()["detail"] == "The trigger changed; reload"
    off = await activate_trigger(client, "flag_high_value", None, 1, "trigger-off-2")
    assert off.json()["status"] == "inactive"
    assert await rows(settings, "SELECT count(*) FROM trigger_members") == [(0,)]


async def test_trigger_history_is_append_only(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await activate_action(client)
    assert (await save_trigger(client, high_value(), "trigger-0001")).status_code == 201
    database = Database(settings)
    try:
        with pytest.raises(DBAPIError, match="Trigger history is immutable"):
            async with database.engine.begin() as connection:
                await connection.execute(text("UPDATE trigger_versions SET created_by = 'x'"))
    finally:
        await database.close()


async def test_definitions_drop_linked_objects_the_reader_cannot_see(
    shipping: None,
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    settings: Settings,
) -> None:
    # Given a trigger linked to S4, which only root readers see, and to S2, which every user sees
    await hide_secret_shipment(settings)
    await activate_action(client)
    s4 = {"link_type": "employed", "object_id": "S4"}
    s2 = {"link_type": "employed", "object_id": "S2"}
    watch = {"kind": "base", "types": ["shipment"], "linked_to": [s4, s2]}
    assert (await save_trigger(client, high_value(watch=watch), "trigger-0001")).status_code == 201

    # When the investigator, who can't see S4, reads the definition and its versions
    listed = await investigator.get(f"{BASE}/triggers")
    versions = await investigator.get(f"{BASE}/triggers/flag_high_value/versions")

    # Then the S4 entry is absent, with no placeholder, and the S2 entry stays
    assert listed.json()[0]["definition"]["watch"]["linked_to"] == [s2 | {"direction": "either"}]
    assert versions.json()[0]["watch"]["linked_to"] == [s2 | {"direction": "either"}]
    for body in (listed.text, versions.text):
        assert "S4" not in body
        assert "hidden" not in body

    # And a version linked to S4 alone still lists for her, with no linked entry
    only_s4 = high_value(watch={"kind": "base", "types": ["shipment"], "linked_to": [s4]})
    assert (await save_trigger(client, only_s4, "trigger-0002")).status_code == 201
    [latest, first] = (await investigator.get(f"{BASE}/triggers/flag_high_value/versions")).json()
    assert (latest["version"], latest["watch"]["linked_to"]) == (2, [])
    assert first["watch"]["linked_to"] == [s2 | {"direction": "either"}]

    # And a reader of S4 reads every stored entry
    full = (await client.get(f"{BASE}/triggers/flag_high_value/versions")).json()
    assert [item["object_id"] for item in full[1]["watch"]["linked_to"]] == ["S4", "S2"]
    assert [item["object_id"] for item in full[0]["watch"]["linked_to"]] == ["S4"]


def approval_path(trigger_id: str, version: int) -> str:
    return f"{BASE}/triggers/{trigger_id}/versions/{version}/approval"


async def test_version_approval_answers_as_activation_decides(
    org: org_fixture.Org,
    shipping: None,
    client: httpx.AsyncClient,
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given version 1 of a trigger ana saved
    await activate_action(client)
    vic, gil = client_as("vic"), client_as("gil")
    assert (await save_trigger(client_as("ana"), high_value(), "trigger-0001")).status_code == 201

    # When each D16 user asks whether they may approve it
    path = approval_path("flag_high_value", 1)
    answers = {sid: await client_as(sid).get(path) for sid in ("ana", "vic", "ben", "gil")}

    # Then the author hears the self rule, the read-only Team the higher-Team rule
    assert answers["ana"].json() == {"can_approve": False, "reason": SAME_PERSON}
    assert answers["vic"].json() == {"can_approve": False, "reason": HIGHER_TEAM_ONLY}
    # And her parent Team and the global approver may approve it
    assert answers["ben"].json() == {"can_approve": True, "reason": None}
    assert answers["gil"].json() == {"can_approve": True, "reason": None}
    assert all(answer.status_code == 200 for answer in answers.values())
    # And the activation agrees
    activated = await activate_trigger(gil, "flag_high_value", 1, None, "trigger-on", headers=None)
    assert activated.status_code == 200, activated.text

    # When a capable approver and the read-only Team ask about versions that do not exist
    capable = await gil.get(approval_path("flag_high_value", 9))
    unknown = [await vic.get(approval_path(t, 9)) for t in ("flag_high_value", "nope_trigger")]
    refused = await activate_trigger(vic, "flag_high_value", 9, 1, "trigger-9", headers=None)

    # Then only the capable approver learns the version is unknown
    assert (capable.status_code, capable.json()) == (404, {"detail": "Trigger version not found"})
    for answer in unknown:
        assert (answer.status_code, answer.json()) == (
            200,
            {"can_approve": False, "reason": HIGHER_TEAM_ONLY},
        )
    # And the read-only Team's activation is refused with the same sentence
    assert (refused.status_code, refused.json()) == (403, {"detail": HIGHER_TEAM_ONLY})

    # And a user without a Team is asked to get one
    denied = await client_as("zoe").get(path)
    assert (denied.status_code, denied.json()) == (403, {"detail": NO_TEAM})


async def test_version_approval_needs_every_linked_record_read(
    settings: Settings,
    org: org_fixture.Org,
    shipping: None,
    client: httpx.AsyncClient,
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given a version linked to S4, which only the root Team reads
    await hide_secret_shipment(settings)
    await activate_action(client)
    s4 = {"link_type": "employed", "object_id": "S4"}
    watch = {"kind": "base", "types": ["shipment"], "linked_to": [s4]}
    assert (await save_trigger(client, high_value(watch=watch), "trigger-0001")).status_code == 201
    gil = client_as("gil")

    # When gil, a global approver who can't read S4, asks and then activates it
    answer = await gil.get(approval_path("flag_high_value", 1))
    refused = await activate_trigger(gil, "flag_high_value", 1, None, "trigger-on", headers=None)

    # Then both carry the read rule's sentence
    assert (answer.status_code, answer.json()) == (
        200,
        {"can_approve": False, "reason": CANNOT_READ_ALL},
    )
    assert (refused.status_code, refused.json()) == (403, {"detail": CANNOT_READ_ALL})
