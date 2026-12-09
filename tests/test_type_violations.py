import httpx
import pytest
from object_set_seed import user_client
from test_type_migration import crate_limit
from type_change_support import BASE, SECRET_SOURCE, hide_secret_shipment, shipping

from harbor.config import Settings

pytestmark = pytest.mark.anyio
_ = shipping
FLAGGED = {"set": {"kind": "base", "types": ["shipment"], "violations": True}, "limit": 50}


async def test_detail_lists_the_violation_and_keeps_the_value(
    shipping: None, client: httpx.AsyncClient
) -> None:
    await crate_limit(client)
    detail = (await client.get(f"{BASE}/objects/S2")).json()
    assert detail["violations"] == [
        {
            "property": "received_crates",
            "rule": "range",
            "message": "140 is outside 0–100 (Crate count)",
        }
    ]
    assert detail["object"]["properties"]["received_crates"] == 140
    assert detail["type_status"] == "active"
    assert [v["id"] for v in detail["value_types"]] == ["crate_count"]
    assert (await client.get(f"{BASE}/objects/S1")).json()["violations"] == []


async def test_has_violations_set_returns_the_flagged_visible_shipments(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await hide_secret_shipment(settings)
    await crate_limit(client)
    page = (await client.post(f"{BASE}/object-sets/query", json=FLAGGED)).json()
    assert ([o["id"] for o in page["items"]], page["total"]) == (["S2", "S4"], 2)
    async with user_client(settings, "investigator") as uncleared:
        seen = await uncleared.post(f"{BASE}/object-sets/query", json=FLAGGED)
        assert ([o["id"] for o in seen.json()["items"]], seen.json()["total"]) == (["S2"], 1)
        assert "S4" not in seen.text and "HL-4" not in seen.text
        hidden = await uncleared.get(f"{BASE}/objects/S4")
        assert hidden.status_code == 404
    plain = {"set": {"kind": "base", "types": ["shipment"]}, "limit": 50}
    assert (await client.post(f"{BASE}/object-sets/query", json=plain)).json()["total"] == 4


async def test_link_violations_reach_the_detail_and_graph(
    shipping: None, client: httpx.AsyncClient
) -> None:
    from type_change_support import approved

    after = {
        "id": "employed",
        "version": 2,
        "label": "Employed by",
        "directional": True,
        "allowed_pairs": [],
    }
    await approved(
        client,
        type_kind="link",
        subject="link_type",
        type_id="employed",
        after=after,
        reason="Nobody is employed",
    )
    detail = (await client.get(f"{BASE}/objects/P1")).json()
    assert detail["link_violations"]["L1"][0]["rule"] == "pair"
    graph = (await client.post(f"{BASE}/graph", json={"node_ids": ["P1", "O1"]})).json()
    assert graph["link_violations"]["L1"][0]["rule"] == "pair"


async def test_validation_dry_run_applies_value_types(
    shipping: None, client: httpx.AsyncClient
) -> None:
    await crate_limit(client)
    candidate = {
        "id": "S9",
        "type_id": "shipment",
        "type_version": 2,
        "name": "HL-9",
        "properties": {"received_crates": 140},
    }
    response = await client.post(f"{BASE}/objects/validate", json=candidate)
    assert (response.status_code, response.json()["detail"]) == (
        422,
        "received_crates: 140 is outside 0–100 (Crate count)",
    )
    fine = {**candidate, "properties": {"received_crates": 90}}
    assert (await client.post(f"{BASE}/objects/validate", json=fine)).status_code == 200


async def test_cardinality_flags_ignore_links_the_viewer_cannot_see(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    from type_change_support import approved

    from harbor.database import Database
    from harbor.ontology_contracts import LinkRecord
    from harbor.ontology_writes import Cause, add_links, delete_records

    await hide_secret_shipment(settings)
    ships = {
        "id": "ships",
        "version": 1,
        "label": "Ships",
        "directional": True,
        "allowed_pairs": [{"source": "organization", "target": "shipment"}],
    }
    await approved(
        client,
        type_kind="link",
        subject="link_type",
        type_id="ships",
        base_version=0,
        after=ships,
        reason="Who shipped what",
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await add_links(
                session,
                [
                    LinkRecord(
                        id="V1",
                        type_id="ships",
                        source_id="O1",
                        target_id="S1",
                        evidence_ids=["E1"],
                    ),
                    LinkRecord(
                        id="H1",
                        type_id="ships",
                        source_id="O1",
                        target_id="S1",
                        evidence_ids=["E2"],
                        data_source_id=SECRET_SOURCE,
                    ),
                ],
                Cause("test", "setup", "test"),
            )
    finally:
        await database.close()
    await approved(
        client,
        type_kind="link",
        subject="link_type",
        type_id="ships",
        after={**ships, "version": 2, "cardinality": "one_to_many"},
        reason="One shipper",
    )
    held = (await client.get(f"{BASE}/objects/S1")).json()
    assert held["link_violations"]["V1"][0]["rule"] == "cardinality"
    async with user_client(settings, "investigator") as uncleared:
        seen = await uncleared.get(f"{BASE}/objects/S1")
        assert "V1" not in seen.json()["link_violations"]
        assert "H1" not in seen.text
        graph = await uncleared.post(f"{BASE}/graph", json={"node_ids": ["S1", "O1"]})
        assert graph.json()["link_violations"] == {}
        database = Database(settings)
        try:
            async with database.sessions.begin() as session:
                await delete_records(session, "link", ["H1"], Cause("test", "setup", "gone"))
        finally:
            await database.close()
        assert (await uncleared.get(f"{BASE}/objects/S1")).content == seen.content
