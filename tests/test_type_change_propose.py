import httpx
import pytest
from object_set_seed import user_client
from type_change_support import (
    BASE,
    CRATE_COUNT,
    approved,
    case_version,
    definition,
    propose_type_change,
    review,
    shipping,
    with_property,
)

from harbor.config import Settings

pytestmark = pytest.mark.anyio
_ = shipping
INCOTERM_PROPERTY = {"name": "incoterm", "label": "Incoterm", "kind": "text", "nullable": True}


def shipment_v2(**update: object) -> dict:
    return definition(**{"properties": [*with_property(0), INCOTERM_PROPERTY], **update})


async def proposals(client: httpx.AsyncClient) -> list[dict]:
    return (await client.get(f"{BASE}/workspace")).json()["proposals"]


async def test_compatible_change_is_proposed(shipping: None, client: httpx.AsyncClient) -> None:
    response = await propose_type_change(client, after=shipment_v2())
    assert response.status_code == 200, response.text
    change = response.json()["changes"]["type_change"]
    assert change["classification"]["kind"] == "compatible"
    assert (change["base_version"], change["after"]["version"]) == (1, 2)
    assert change["before"]["version"] == 1
    assert change["status_before"] == change["status_after"] == "active"
    audit = (await client.get(f"{BASE}/workspace")).json()["audit"]
    assert any(
        e["operation"] == "type.proposed" and e["target_id"] == "object:shipment:2" for e in audit
    )


async def test_attaching_a_range_is_constraining(shipping: None, client: httpx.AsyncClient) -> None:
    await approved(
        client,
        type_kind="value",
        subject="value_type",
        type_id="crate_count",
        base_version=0,
        after=CRATE_COUNT,
        reason="Crates are counted 0-100",
    )
    response = await propose_type_change(
        client,
        after=definition(
            properties=with_property(3, value_type={"id": "crate_count", "version": 1})
        ),
    )
    assert response.status_code == 200, response.text
    change = response.json()["changes"]["type_change"]
    assert change["classification"]["kind"] == "constraining"
    assert any(r["path"] == "properties.3.value_type" for r in change["classification"]["reasons"])


async def test_kind_change_is_refused_and_nothing_is_stored(
    shipping: None, client: httpx.AsyncClient
) -> None:
    before = await proposals(client)
    response = await propose_type_change(
        client, after=definition(properties=with_property(2, kind="text"))
    )
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert (detail["path"], detail["rule"]) == ("definition.properties.2.kind", "kind")
    assert await proposals(client) == before


async def test_stale_base_and_taken_ids(shipping: None, client: httpx.AsyncClient) -> None:
    await approved(client, after=shipment_v2())
    stale = await propose_type_change(client, after=shipment_v2())
    assert (stale.status_code, stale.json()["detail"]) == (
        409,
        "This type has a newer version; reload",
    )
    vessel = {
        "id": "vessel",
        "version": 1,
        "label": "Vessel",
        "properties": [{"name": "imo", "label": "IMO", "kind": "text", "nullable": True}],
    }
    created = await propose_type_change(client, type_id="vessel", base_version=0, after=vessel)
    assert created.status_code == 200, created.text
    assert created.json()["changes"]["type_change"]["status_after"] == "experimental"
    assert (await review(client, created.json()["id"])).status_code == 200
    again = await propose_type_change(client, type_id="vessel", base_version=0, after=vessel)
    assert (again.status_code, again.json()["detail"]) == (409, "That id is taken")
    as_link = await propose_type_change(
        client,
        type_id="vessel",
        type_kind="link",
        subject="link_type",
        base_version=0,
        after={"id": "vessel", "label": "V", "allowed_pairs": []},
    )
    assert (as_link.status_code, as_link.json()["detail"]) == (409, "That id is taken")


async def test_roles(shipping: None, client: httpx.AsyncClient, settings: Settings) -> None:
    # Given a user without a Team and a member of a read-only Team
    version = await case_version(client)
    async with user_client(settings, "viewer") as viewer:
        # When the user without a Team proposes a type change, she is refused
        refused = await propose_type_change(viewer, after=shipment_v2(), expected_version=version)
        assert (refused.status_code, refused.json()) == (
            403,
            {"detail": "Ask a system admin to assign you to a Team."},
        )
    async with user_client(settings, "investigator") as investigator:
        # When the read-only member proposes one, she may, but she can't approve it herself
        response = await propose_type_change(investigator, after=shipment_v2())
        assert response.status_code == 200, response.text
        own = await review(investigator, response.json()["id"], headers=None)
        assert (own.status_code, own.json()) == (403, {"detail": "You proposed this change"})
    # Then the approver approves it
    assert (await review(client, response.json()["id"])).status_code == 200


async def test_oversized_definition_and_replays(shipping: None, client: httpx.AsyncClient) -> None:
    big = shipment_v2(
        description="x" * 900,
        properties=[
            *with_property(0),
            *(
                {"name": f"p{i}", "label": "L" * 300, "kind": "text", "nullable": True}
                for i in range(220)
            ),
        ],
    )
    response = await propose_type_change(client, after=big)
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["path"] in {"definition", "definition.properties"}
    first = await propose_type_change(client, after=shipment_v2(), key="replay-key-0001")
    second = await propose_type_change(client, after=shipment_v2(), key="replay-key-0001")
    assert (first.status_code, second.status_code) == (200, 200)
    assert first.json()["id"] == second.json()["id"]
    other = await propose_type_change(
        client, after=shipment_v2(label="Cargo"), key="replay-key-0001"
    )
    assert other.status_code == 409


async def test_competing_proposals(shipping: None, client: httpx.AsyncClient) -> None:
    first = await propose_type_change(client, after=shipment_v2())
    second = await propose_type_change(client, after=shipment_v2(label="Consignment"))
    assert (await review(client, first.json()["id"])).status_code == 200
    version = await case_version(client)
    conflict = await review(client, second.json()["id"])
    assert (conflict.status_code, conflict.json()["detail"]) == (
        409,
        "Another type change was approved first; propose again",
    )
    pending = next(p for p in await proposals(client) if p["id"] == second.json()["id"])
    assert pending["status"] == "pending"
    assert await case_version(client) == version
    rejected = await review(client, second.json()["id"], "rejected")
    assert rejected.status_code == 200 and rejected.json()["status"] == "rejected"


async def test_change_type_needs_a_type_change(shipping: None, client: httpx.AsyncClient) -> None:
    response = await client.post(
        f"{BASE}/proposals",
        json={
            "title": "Change",
            "action": "change_type",
            "idempotency_key": "no-type-change-1",
            "expected_version": await case_version(client),
            "evidence_ids": [],
        },
    )
    assert response.status_code == 422
    stray = await client.post(
        f"{BASE}/proposals",
        json={
            "title": "Task",
            "action": "create_task",
            "idempotency_key": "stray-type-change",
            "expected_version": await case_version(client),
            "evidence_ids": [],
            "type_change": {
                "subject": "status",
                "type_kind": "object",
                "type_id": "shipment",
                "base_version": 1,
                "status": "deprecated",
                "reason": "No longer used",
            },
        },
    )
    assert stray.status_code == 422
