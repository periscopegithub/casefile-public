from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy import select, text
from type_change_support import (
    BASE,
    CRATE_COUNT,
    EVIDENCE,
    approved,
    case_version,
    definition,
    propose_type_change,
    review,
    shipping,
    with_property,
)

from harbor import type_violations
from harbor.config import Settings
from harbor.database import Database
from harbor.ontology import OntologyError
from harbor.ontology_contracts import ObjectRecord
from harbor.ontology_rows import ObjectRow, ObjectTypeRow, RecordVersionRow
from harbor.ontology_writes import Cause, create_objects

pytestmark = pytest.mark.anyio
_ = shipping
INCOTERM_PROPERTY = {"name": "incoterm", "label": "Incoterm", "kind": "text", "nullable": True}


async def rows(settings: Settings, sql: str, **params: object) -> list[tuple]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return [tuple(r) for r in await session.execute(text(sql), params)]
    finally:
        await database.close()


async def violations(settings: Settings) -> list[tuple]:
    return await rows(
        settings,
        "SELECT record_kind, record_id, property, rule FROM ontology_violations "
        "ORDER BY 1, 2, 3, 4",
    )


async def crate_limit(client: httpx.AsyncClient) -> dict:
    await approved(
        client,
        type_kind="value",
        subject="value_type",
        type_id="crate_count",
        base_version=0,
        after=CRATE_COUNT,
        reason="Crates are counted 0-100",
    )
    return await approved(
        client,
        after=definition(
            properties=with_property(3, value_type={"id": "crate_count", "version": 1})
        ),
    )


async def test_approval_moves_every_record_with_history(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    version = await case_version(client)
    proposal = await approved(
        client, after=definition(properties=[*with_property(0), INCOTERM_PROPERTY])
    )
    assert await case_version(client) == version + 1
    assert await rows(
        settings,
        "SELECT type_id, type_version, version, count(*) FROM ontology_objects "
        "GROUP BY 1, 2, 3 ORDER BY 1",
    ) == [("organization", 1, 1, 1), ("person", 1, 1, 1), ("shipment", 2, 2, 3)]
    history = await rows(
        settings,
        "SELECT record_id, version, operation, actor, payload ->> 'type_version' "
        "FROM ontology_record_versions WHERE cause_id = :cause ORDER BY 1",
        cause=proposal["id"],
    )
    assert history == [(i, 2, "updated", org_fixture.APPROVER, "2") for i in ("S1", "S2", "S3")]
    assert await rows(
        settings,
        "SELECT version FROM ontology_object_types WHERE id = 'shipment' ORDER BY 1",
    ) == [(1,), (2,)]
    detail = (await client.get(f"{BASE}/objects/S2")).json()
    assert detail["object"]["type_version"] == 2 and detail["definition"]["version"] == 2
    entries = (await client.get(f"{BASE}/objects/S2/history")).json()
    newest = entries[0]
    assert (newest["kind"], newest["operation"], newest["cause_id"]) == (
        "object",
        "updated",
        proposal["id"],
    )
    assert newest["payload"]["type_version"] == 2


async def test_constraining_change_flags_and_later_selection_clears(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await crate_limit(client)
    assert await violations(settings) == [("object", "S2", "received_crates", "range")]
    detail = await rows(
        settings,
        "SELECT detail ->> 'message' FROM ontology_violations",
    )
    assert detail == [("140 is outside 0–100 (Crate count)",)]
    s2 = (await client.get(f"{BASE}/objects/S2")).json()["object"]
    response = await client.post(
        f"{BASE}/proposals",
        json={
            "action": "select_property_value",
            "title": "Use the recount",
            "target_id": "S2",
            "expected_version": await case_version(client),
            "evidence_ids": ["E1"],
            "idempotency_key": str(uuid4()),
            "property_selection": {
                "assertion_id": "S2:received:90",
                "expected_object_version": s2["version"],
                "reason": "Recounted",
            },
        },
    )
    assert response.status_code == 200, response.text
    assert (await review(client, response.json()["id"])).status_code == 200
    assert await violations(settings) == []
    again = await client.post(
        f"{BASE}/proposals",
        json={
            "action": "select_property_value",
            "title": "Back to 140",
            "target_id": "S2",
            "expected_version": await case_version(client),
            "evidence_ids": ["E1"],
            "idempotency_key": str(uuid4()),
            "property_selection": {
                "assertion_id": "S2:received:140",
                "expected_object_version": s2["version"] + 1,
                "reason": "Original",
            },
        },
    )
    assert again.status_code == 200, again.text
    assert (await review(client, again.json()["id"])).status_code == 422


async def test_new_writes_must_comply(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await crate_limit(client)
    database = Database(settings)
    try:
        with pytest.raises(OntologyError, match="received_crates: 140 is outside 0–100"):
            async with database.sessions.begin() as session:
                await create_objects(
                    session,
                    [
                        ObjectRecord(
                            id="S9",
                            type_id="shipment",
                            type_version=2,
                            name="HL-9",
                            properties={"received_crates": 140},
                        )
                    ],
                    Cause("test", "setup", "test"),
                )
    finally:
        await database.close()


async def test_removing_a_pair_flags_links_without_deleting_them(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    after = {
        "id": "employed",
        "version": 2,
        "label": "Employed by",
        "directional": True,
        "allowed_pairs": [],
    }
    proposal = await approved(
        client,
        type_kind="link",
        subject="link_type",
        type_id="employed",
        after=after,
        reason="Nobody is employed",
    )
    assert proposal["changes"]["type_change"]["classification"]["kind"] == "constraining"
    assert await violations(settings) == [("link", "L1", "_link", "pair")]
    assert await rows(settings, "SELECT id, type_version FROM ontology_links") == [("L1", 2)]


async def test_failure_after_the_update_rolls_everything_back(
    shipping: None, client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    response = await propose_type_change(
        client, after=definition(properties=[*with_property(0), INCOTERM_PROPERTY])
    )
    version = await case_version(client)

    async def explode(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("injected")

    monkeypatch.setattr(type_violations, "recompute_objects", explode)
    with pytest.raises(RuntimeError, match="injected"):
        await review(client, response.json()["id"])
    monkeypatch.undo()
    database = Database(settings)
    try:
        async with database.sessions() as session:
            assert await session.get(ObjectTypeRow, ("shipment", 2)) is None
            types = await session.scalars(select(ObjectRow.type_version))
            assert set(types) == {1}
            cause = await session.scalar(
                select(RecordVersionRow.id).where(
                    RecordVersionRow.cause_id == response.json()["id"]
                )
            )
            assert cause is None
    finally:
        await database.close()
    assert await case_version(client) == version
    status = next(
        p
        for p in (await client.get(f"{BASE}/workspace")).json()["proposals"]
        if p["id"] == response.json()["id"]
    )["status"]
    assert status == "pending"


async def test_pending_create_is_restamped_to_the_latest_version(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    create = await client.post(
        f"{BASE}/proposals",
        json={
            "action": "create_object",
            "title": "Add a shipment",
            "parameters": {"object_type": "shipment", "name": "HL-7"},
            "expected_version": await case_version(client),
            "evidence_ids": [EVIDENCE.id],
            "quote": "Northwind shipped both",
            "idempotency_key": str(uuid4()),
        },
    )
    assert create.status_code == 200, create.text
    assert create.json()["changes"]["objects"][0]["type_version"] == 1
    await approved(client, after=definition(properties=[*with_property(0), INCOTERM_PROPERTY]))
    assert (await review(client, create.json()["id"])).status_code == 200
    assert await rows(
        settings,
        "SELECT type_version FROM ontology_objects WHERE name = 'HL-7'",
    ) == [(2,)]
