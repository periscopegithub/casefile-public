from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from type_change_support import (
    BASE,
    CRATE_COUNT,
    approved,
    definition,
    hide_secret_shipment,
    shipping,
    with_property,
)

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_writes import Cause, delete_records

pytestmark = pytest.mark.anyio
_ = shipping
RANGE = {
    "subject": "object_type",
    "type_kind": "object",
    "type_id": "shipment",
    "base_version": 1,
    "reason": "Crates are counted",
}


async def range_body(client: httpx.AsyncClient) -> dict:
    await approved(
        client,
        type_kind="value",
        subject="value_type",
        type_id="crate_count",
        base_version=0,
        after=CRATE_COUNT,
        reason="Crates are counted 0-100",
    )
    return {
        **RANGE,
        "definition": definition(
            properties=with_property(3, value_type={"id": "crate_count", "version": 1})
        ),
    }


async def test_counts_match_the_records_for_a_cleared_reviewer(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await hide_secret_shipment(settings)
    body = await range_body(client)
    response = await client.post(f"{BASE}/types/preview", json=body)
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["classification"]["kind"] == "constraining"
    assert preview["records_to_migrate"] == 4
    assert preview["records_flagged"] == 2
    assert preview["violations"] == [
        {
            "rule": "range",
            "count": 2,
            "records": [{"id": "S2", "name": "HL-2"}, {"id": "S4", "name": "HL-4"}],
        }
    ]


async def test_uncleared_reviewer_sees_only_visible_records_byte_for_byte(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await hide_secret_shipment(settings)
    body = await range_body(client)
    async with user_client(settings, "investigator") as uncleared:
        hidden = await uncleared.post(f"{BASE}/types/preview", json=body)
        assert hidden.status_code == 200, hidden.text
        assert hidden.json()["records_to_migrate"] == 3
        assert hidden.json()["violations"][0]["count"] == 1
        assert "S4" not in hidden.text and "HL-4" not in hidden.text
        database = Database(settings)
        try:
            async with database.sessions.begin() as session:
                await delete_records(session, "object", ["S4"], Cause("test", "setup", "t"))
        finally:
            await database.close()
        gone = await uncleared.post(f"{BASE}/types/preview", json=body)
        assert gone.content == hidden.content


async def test_viewers_cannot_preview(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    async with user_client(settings, "viewer") as viewer:
        response = await viewer.post(
            f"{BASE}/types/preview", json={**RANGE, "definition": definition()}
        )
        assert response.status_code == 403


async def test_references_name_active_action_types_and_datasets(
    shipping: None, client: httpx.AsyncClient
) -> None:
    action = {
        "id": "record_employment",
        "label": "Record employment",
        "parameters": [
            {"name": "person", "label": "Person", "kind": "object", "object_types": ["person"]},
            {"name": "org", "label": "Org", "kind": "object", "object_types": ["organization"]},
        ],
        "edits": [{"op": "create_link", "type": "employed", "source": "$person", "target": "$org"}],
        "evidence": {"min_sources": 1, "quote_required": True},
    }
    saved = await client.post(
        f"{BASE}/action-types/record_employment/versions",
        json={"request_id": str(uuid4()), "definition": action},
    )
    assert saved.status_code == 201, saved.text
    active = await client.post(
        f"{BASE}/action-types/record_employment/activation",
        json={"request_id": str(uuid4()), "version": 1, "expected_active_version": None},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert active.status_code == 200, active.text
    dataset = await client.post(
        f"{BASE}/datasets",
        json={
            "name": "Employment",
            "kind": "relationship",
            "type_id": "employed",
            "request_id": str(uuid4()),
        },
    )
    assert dataset.status_code == 201, dataset.text
    employed = {
        "id": "employed",
        "version": 2,
        "label": "Works at",
        "directional": True,
        "allowed_pairs": [{"source": "person", "target": "organization"}],
    }
    response = await client.post(
        f"{BASE}/types/preview",
        json={
            "subject": "link_type",
            "type_kind": "link",
            "type_id": "employed",
            "base_version": 1,
            "definition": employed,
            "reason": "Relabel",
        },
    )
    assert response.status_code == 200, response.text
    references = response.json()["references"]
    assert references["action_types"] == ["record_employment"]
    assert references["datasets"] == [dataset.json()["id"]]
    assert response.json()["records_to_migrate"] == 1


async def test_refused_preview_names_the_field(shipping: None, client: httpx.AsyncClient) -> None:
    response = await client.post(
        f"{BASE}/types/preview",
        json={**RANGE, "definition": definition(properties=with_property(2, kind="text"))},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["path"] == "definition.properties.2.kind"


async def test_impact_at_proposal_is_only_shown_to_the_proposer(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await hide_secret_shipment(settings)
    body = await range_body(client)
    from type_change_support import propose_type_change

    created = await propose_type_change(
        client, after=body["definition"], reason="Crates are counted"
    )
    assert created.status_code == 200, created.text
    impact = created.json()["changes"]["type_change"]["impact_at_proposal"]
    assert impact["violations"][0]["count"] == 2
    async with user_client(settings, "investigator") as uncleared:
        proposals = (await uncleared.get(f"{BASE}/workspace")).json()["proposals"]
        mine = next(p for p in proposals if p["id"] == created.json()["id"])
        assert mine["changes"]["type_change"]["impact_at_proposal"] is None
        assert "HL-4" not in str(proposals)
