from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import httpx
import pytest
from object_set_seed import TYPES, seed_sets, user_client
from sqlalchemy import select

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import ObjectType
from harbor.ontology_rows import ObjectRow, ObjectTypeRow
from harbor.org_rules import ACCOUNT_NOT_SET_UP

pytestmark = pytest.mark.anyio
SAVED = "/api/object-sets/saved"
OVER_30: dict[str, Any] = {
    "kind": "base",
    "types": ["person"],
    "filters": [{"property": "age", "op": "range", "gte": 30}],
}


@pytest.fixture
async def seeded(settings: Settings) -> AsyncIterator[None]:
    database = Database(settings)
    try:
        await seed_sets(
            database,
            {
                "local-developer": "reviewer",
                "set-viewer": "investigator",
                "set-reviewer": "reviewer",
            },
        )
    finally:
        await database.close()
    yield


async def save(
    client: httpx.AsyncClient,
    name: str,
    raw: dict[str, Any] = OVER_30,
    set_id: str | None = None,
    expected: int | None = None,
) -> httpx.Response:
    return await client.put(
        f"{SAVED}/{set_id or uuid4()}",
        json={"name": name, "set": raw, "expected_version": expected},
    )


async def test_saved_sets_round_trip(client: httpx.AsyncClient, seeded: None) -> None:
    set_id = str(uuid4())
    created = await save(client, "  Over 30 ", set_id=set_id)
    assert created.status_code == 200, created.text
    assert (created.json()["name"], created.json()["version"]) == ("Over 30", 1)
    listing = (await client.get(SAVED)).json()
    assert [(item["id"], item["stale"]) for item in listing] == [(set_id, False)]
    assert (await client.get(f"{SAVED}/{set_id}")).json()["set"]["filters"][0]["gte"] == 30
    run = (await client.post(f"{SAVED}/{set_id}/query", json={"limit": 5})).json()
    adhoc = (await client.post("/api/object-sets/query", json={"set": OVER_30, "limit": 5})).json()
    assert run == adhoc
    renamed = await save(client, "People over 30", set_id=set_id, expected=1)
    assert renamed.json()["version"] == 2
    gone = await client.delete(f"{SAVED}/{set_id}?expected_version=2")
    assert gone.status_code == 200
    assert (await client.get(SAVED)).json() == []
    assert (await client.get(f"{SAVED}/{set_id}")).status_code == 404


async def test_saved_sets_are_private_and_open_to_viewers(
    client: httpx.AsyncClient, settings: Settings, seeded: None
) -> None:
    set_id = str(uuid4())
    await save(client, "Mine", set_id=set_id)
    async with user_client(settings, "set-reviewer") as reviewer:
        assert (await reviewer.get(SAVED)).json() == []
        assert (await reviewer.get(f"{SAVED}/{set_id}")).status_code == 404
        assert (await reviewer.post(f"{SAVED}/{set_id}/query", json={})).status_code == 404
    async with user_client(settings, "set-viewer") as viewer:
        assert (await save(viewer, "Mine")).status_code == 200
    async with user_client(settings, "set-outsider") as outsider:
        refused = await outsider.get(SAVED)
        assert (refused.status_code, refused.json()) == (403, {"detail": ACCOUNT_NOT_SET_UP})


async def test_saved_set_conflicts_and_cap(client: httpx.AsyncClient, seeded: None) -> None:
    set_id = str(uuid4())
    await save(client, "First", set_id=set_id)
    stale = await save(client, "First", set_id=set_id, expected=7)
    assert (stale.status_code, stale.json()["detail"]) == (
        409,
        "Set changed in another session; reload before saving",
    )
    missing = await save(client, "Ghost", expected=1)
    assert (missing.status_code, missing.json()["detail"]) == (
        409,
        "Set no longer exists; save a new set",
    )
    duplicate = await save(client, "first")
    assert duplicate.status_code == 200
    clash = await save(client, "First")
    assert (clash.status_code, clash.json()["detail"]) == (
        409,
        "A saved set with this name already exists",
    )
    for index in range(18):
        assert (await save(client, f"Set {index}")).status_code == 200
    full = await save(client, "One too many")
    assert (full.status_code, full.json()["detail"]) == (409, "Maximum 20 saved sets per account")
    wrong = await client.delete(f"{SAVED}/{set_id}?expected_version=3")
    assert (wrong.status_code, wrong.json()["detail"]) == (
        409,
        "Set changed in another session; reload before deleting",
    )
    invalid = await save(
        client, "Bad", {"kind": "base", "filters": [{"property": "x", "op": "missing"}]}
    )
    assert invalid.status_code == 422
    assert invalid.json()["detail"]["path"] == "set.filters.0.property"


async def test_sets_go_stale_when_their_types_change(
    client: httpx.AsyncClient, settings: Settings, seeded: None
) -> None:
    set_id = str(uuid4())
    await save(client, "Over 30", set_id=set_id)
    person = next(t for t in TYPES if t.id == "person")
    retyped = ObjectType(
        id="person",
        version=2,
        label="Person",
        properties=[p for p in person.properties if p.name != "age"],
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            session.add(
                ObjectTypeRow(id="person", version=2, payload=retyped.model_dump(mode="json"))
            )
            await session.flush()
            for row in await session.scalars(
                select(ObjectRow).where(ObjectRow.type_id == "person")
            ):
                row.type_version = 2
                row.payload = {**row.payload, "type_version": 2}
    finally:
        await database.close()
    listing = (await client.get(SAVED)).json()
    assert listing[0]["stale"] is True
    assert listing[0]["stale_reason"] == "set.filters.0.property: Unknown property age"
    run = await client.post(f"{SAVED}/{set_id}/query", json={})
    assert run.status_code == 422
    assert run.json()["detail"]["path"] == "set.filters.0.property"
