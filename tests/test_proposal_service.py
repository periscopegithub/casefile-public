from uuid import uuid4

import httpx
import org_fixture
import pytest
from fastapi import HTTPException
from test_task_visibility import FLAG
from type_change_support import BASE, case_version, shipping

from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.proposal_service import submit_proposal
from harbor.requests import ProposalRequest
from harbor.schemas import ProposalOrigin
from harbor.store import load_workspace

pytestmark = pytest.mark.anyio
_ = shipping
ORIGIN = ProposalOrigin(
    trigger_id="flag_high_value", trigger_version=1, firing_id="f-1", on_behalf_of="local-developer"
)


async def activate_flag(client: httpx.AsyncClient) -> None:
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


async def test_the_service_records_the_origin_and_approves_automatic_types(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await activate_flag(client)
    request = ProposalRequest(
        title="Flag S1",
        action="flag_shipment",
        parameters={"shipment": "S1"},
        expected_version=await case_version(client),
        idempotency_key="trigger-key-0001",
        evidence_ids=[],
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            created = await submit_proposal(
                session,
                user=Identity(id="local-developer"),
                request=request,
                origin=ORIGIN,
            )
        assert created.status == "approved" and created.origin == ORIGIN
        async with database.sessions.begin() as session:
            replayed = await submit_proposal(
                session,
                user=Identity(id="local-developer"),
                request=request,
                origin=ORIGIN,
            )
            assert replayed.id == created.id
        with pytest.raises(HTTPException) as refused:
            async with database.sessions.begin() as session:
                await submit_proposal(
                    session,
                    user=Identity(id="local-developer"),
                    request=request.model_copy(update={"title": "Something else"}),
                )
        assert refused.value.status_code == 409
        async with database.sessions() as session:
            stored = await load_workspace(session, ontology=False)
        assert [p.origin for p in stored.proposals] == [ORIGIN]
        assert len(stored.tasks) == 1
    finally:
        await database.close()


async def test_the_route_still_replays_by_idempotency_key(
    shipping: None, client: httpx.AsyncClient
) -> None:
    body = {
        "title": "Check the manifest",
        "action": "create_task",
        "expected_version": await case_version(client),
        "idempotency_key": str(uuid4()),
        "evidence_ids": [],
    }
    first = await client.post(f"{BASE}/proposals", json=body)
    second = await client.post(f"{BASE}/proposals", json=body)
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert "origin" not in first.json()
