from collections.abc import AsyncIterator
from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from type_change_support import BASE, case_version, hide_secret_shipment, shipping

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database
from harbor.schemas import Proposal, ProposalOrigin

pytestmark = pytest.mark.anyio
_ = shipping
FLAG = {
    "id": "flag_shipment",
    "version": 1,
    "label": "Flag shipment",
    "description": "",
    "parameters": [{"name": "shipment", "label": "Shipment", "kind": "object"}],
    "edits": [{"op": "create_task", "title": "Review the flagged shipment"}],
    "review": "automatic",
    "evidence": {"min_sources": 0, "quote_required": False},
}


@pytest.fixture
async def investigator(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, "investigator") as other:
        yield other


async def flag(client: httpx.AsyncClient, shipment: str) -> str:
    response = await client.post(
        f"{BASE}/proposals",
        json={
            "title": f"Flag {shipment}",
            "action": "flag_shipment",
            "parameters": {"shipment": shipment},
            "expected_version": await case_version(client),
            "idempotency_key": str(uuid4()),
            "evidence_ids": [],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"
    return f"{response.json()['id']}-0"


async def tasks(client: httpx.AsyncClient) -> dict[str, str | None]:
    listed = (await client.get(f"{BASE}/workspace")).json()["tasks"]
    return {t["id"]: t.get("data_source_id") for t in listed}


async def test_tasks_follow_their_proposers_team(
    shipping: None,
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    settings: Settings,
) -> None:
    # Given an automatic task type and a shipment only the root Team can read
    await hide_secret_shipment(settings)
    saved = await client.post(
        f"{BASE}/action-types/flag_shipment/versions",
        json={"request_id": "flag-0001", "definition": FLAG},
    )
    assert saved.status_code == 201, saved.text
    activated = await client.post(
        f"{BASE}/action-types/flag_shipment/activation",
        json={"request_id": "flag-0002", "version": 1, "expected_active_version": None},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert activated.status_code == 200, activated.text

    # When a root Team member raises tasks for the secret shipment and a visible one,
    # and the investigator raises one of her own
    secret = await flag(client, "S4")
    visible = await flag(client, "S1")
    own = await flag(investigator, "S1")

    # Then each task carries its proposer's Team, and the investigator, who reads the
    # root source, sees all three: a task no longer follows its proposal's records
    database = Database(settings)
    try:
        async with database.sessions() as session:
            team = await org_fixture.investigators(session)
    finally:
        await database.close()
    assert team is not None
    full = await tasks(client)
    assert (full[secret], full[visible], full[own]) == (
        org_store.ROOT.id,
        org_store.ROOT.id,
        team.id,
    )
    assert {secret, visible, own} <= set(await tasks(investigator))

    # When her Team loses the root source
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.revoke_source(session, team.id, org_store.ROOT.id)
    finally:
        await database.close()

    # Then the root Team's tasks are gone for her and her own stays
    assert await tasks(investigator) == {own: team.id}


def test_origin_stays_out_of_proposals_without_one() -> None:
    legacy = Proposal(
        id="p1",
        title="Old",
        action="create_task",
        expected_version=1,
        evidence_ids=[],
        proposed_by="a",
        idempotency_key="legacy-key",
    )
    assert "origin" not in legacy.model_dump_json()
    drafted = legacy.model_copy(
        update={
            "origin": ProposalOrigin(
                trigger_id="flag_high_value",
                trigger_version=1,
                firing_id="f1",
                on_behalf_of="local-developer",
            )
        }
    )
    assert Proposal.model_validate_json(drafted.model_dump_json()).origin == drafted.origin
