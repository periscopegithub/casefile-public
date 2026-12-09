from collections.abc import Mapping
from uuid import uuid4

import httpx
import org_fixture
import pytest
from test_dataset_support import approve, create_people, finish_preview, workspace

from harbor.config import Settings
from harbor.ontology_contracts import PropertyAssertion
from harbor.requests import ProposalRequest
from harbor.schemas import Proposal

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
ROOT = "/api"


async def lab_assertions(client: httpx.AsyncClient, settings: Settings) -> list[PropertyAssertion]:
    fixture = await create_people(client)
    await approve(client, await finish_preview(client, settings, fixture))
    value = await workspace(client)
    assert value.ontology is not None
    return value.ontology.assertions


async def propose(client: httpx.AsyncClient, assertion: PropertyAssertion) -> Proposal:
    request = await proposal_request(client, assertion)
    response = await client.post(f"{ROOT}/proposals", json=request)
    assert response.status_code == 200, response.text
    return Proposal.model_validate(response.json())


async def proposal_request(
    client: httpx.AsyncClient, assertion: PropertyAssertion
) -> dict[str, object]:
    value = await workspace(client)
    assert value.ontology is not None
    obj = next(o for o in value.ontology.objects if o.id == assertion.object_id)
    request = ProposalRequest.model_validate(
        {
            "action": "select_property_value",
            "title": f"Select {assertion.property_name} for {obj.id}",
            "target_id": obj.id,
            "expected_version": value.meta.version,
            "evidence_ids": [assertion.source.evidence_id],
            "idempotency_key": str(uuid4()),
            "property_selection": {
                "assertion_id": assertion.id,
                "expected_object_version": obj.version,
                "reason": "Prefer the reviewed revision",
            },
        }
    )
    return request.model_dump(mode="json")


async def decide(
    client: httpx.AsyncClient,
    proposal: Proposal,
    *,
    headers: Mapping[str, str] | None = org_fixture.APPROVER_HEADERS,
) -> httpx.Response:
    return await client.post(
        f"{ROOT}/proposals/{proposal.id}/review", json={"decision": "approved"}, headers=headers
    )


def two_objects(assertions: list[PropertyAssertion]) -> tuple[PropertyAssertion, ...]:
    first = assertions[0]
    second = next(a for a in assertions if a.object_id != first.object_id)
    return first, second


@pytest.mark.parametrize("order", ["forward", "reverse"])
async def test_proposals_on_different_objects_approve_in_either_order(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None, order: str
) -> None:
    first, second = two_objects(await lab_assertions(client, settings))
    proposals = [await propose(client, first), await propose(client, second)]
    assert proposals[0].expected_version == proposals[1].expected_version
    if order == "reverse":
        proposals.reverse()

    for proposal in proposals:
        response = await decide(client, proposal)
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "approved"

    value = await workspace(client)
    assert value.ontology is not None
    versions = {o.id: o.version for o in value.ontology.objects}
    assert versions[first.object_id] == versions[second.object_id] == 2
    assert value.meta.version == proposals[0].expected_version + 2


async def test_second_proposal_on_the_same_object_is_stale(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    assertions = await lab_assertions(client, settings)
    first = assertions[0]
    other = next(
        (a for a in assertions if a.object_id == first.object_id and a.id != first.id), first
    )
    winner, loser = await propose(client, first), await propose(client, other)

    assert (await decide(client, winner)).status_code == 200
    response = await decide(client, loser)

    assert response.status_code == 409
    assert "Object or assertion changed" in response.text
    pending = next(p for p in (await workspace(client)).proposals if p.id == loser.id)
    assert pending.status == "pending"


async def test_task_proposal_made_before_a_property_approval_still_approves(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    first, _ = two_objects(await lab_assertions(client, settings))
    value = await workspace(client)
    task = await client.post(
        f"{ROOT}/proposals",
        json={
            "action": "create_task",
            "title": "Check the manifest",
            "expected_version": value.meta.version,
            "evidence_ids": [first.source.evidence_id],
            "idempotency_key": str(uuid4()),
        },
    )
    assert task.status_code == 200, task.text
    property_proposal = await propose(client, first)

    assert (await decide(client, property_proposal)).status_code == 200
    response = await decide(client, Proposal.model_validate(task.json()))

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"


async def test_object_history_records_the_approval(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    first, _ = two_objects(await lab_assertions(client, settings))
    proposal = await propose(client, first)
    assert (await decide(client, proposal)).status_code == 200

    response = await client.get(f"{ROOT}/objects/{first.object_id}/history")

    assert response.status_code == 200, response.text
    entries = [e for e in response.json() if e["kind"] == "object"]
    assert [(e["version"], e["operation"]) for e in entries] == [(2, "updated"), (1, "created")]
    assert entries[0]["cause_kind"] == "proposal" and entries[0]["cause_id"] == proposal.id
    assert entries[1]["cause_kind"] == "dataset_revision"
    assert (await client.get(f"{ROOT}/objects/missing/history")).status_code == 404


async def test_merge_proposed_before_a_property_approval_still_approves(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    first, second = two_objects(await lab_assertions(client, settings))
    value = await workspace(client)
    merge = await client.post(
        f"{ROOT}/proposals",
        json={
            "action": "merge_entities",
            "title": "Same person",
            "target_id": first.object_id,
            "other_id": second.object_id,
            "expected_version": value.meta.version,
            "evidence_ids": [first.source.evidence_id],
            "idempotency_key": str(uuid4()),
        },
    )
    assert merge.status_code == 200, merge.text
    assert (await decide(client, await propose(client, first))).status_code == 200

    response = await decide(client, Proposal.model_validate(merge.json()))

    assert response.status_code == 200, response.text
    assert (await workspace(client)).merges == {second.object_id: first.object_id}
