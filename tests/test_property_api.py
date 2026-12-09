from dataclasses import replace
from uuid import uuid4

import httpx
import org_fixture
import pytest
from test_dataset_support import (
    approve,
    create_people,
    finish_preview,
    role,
    upload_csv,
    workspace,
)

from harbor.config import Settings
from harbor.graph_contracts import GraphSlice
from harbor.ontology_contracts import ObjectDetail
from harbor.requests import ProposalRequest
from harbor.schemas import Proposal

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
ROOT = "/api"


async def selection_request(client: httpx.AsyncClient) -> ProposalRequest:
    value = await workspace(client)
    assert value.ontology is not None
    assertion = [a for a in value.ontology.assertions if a.property_name == "country"][-1]
    obj = next(o for o in value.ontology.objects if o.id == assertion.object_id)
    return ProposalRequest.model_validate(
        {
            "action": "select_property_value",
            "title": "Select source-backed display",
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


async def test_approved_assertion_lineage_is_viewable_by_viewers(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
) -> None:
    # Given an approved dataset and an investigator whose Team is read-only.
    fixture = await create_people(client)
    revision = await approve(client, await finish_preview(client, settings, fixture))
    request = await selection_request(client)
    assert request.property_selection is not None
    await role(settings, "investigator")
    endpoint = (
        f"{ROOT}/objects/{request.target_id}/assertions/"
        f"{request.property_selection.assertion_id}/lineage"
    )
    # When the investigator reads the assertion lineage.
    response = await client.get(endpoint)
    # Then it includes the exact approved upload and mapping.
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["revision"]["id"] == revision.id
    assert data["upload"]["source_sha256"] == revision.source_sha256
    assert data["mapping"]["version"] == revision.mapping_version


async def test_property_proposal_approvers_duplicate_and_persisted_history(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
) -> None:
    # Given an approved dataset and a proposal by a member of a read-only Team.
    fixture = await create_people(client)
    await approve(client, await finish_preview(client, settings, fixture))
    request = await selection_request(client)
    await role(settings, "investigator")
    response = await client.post(f"{ROOT}/proposals", json=request.model_dump(mode="json"))
    assert response.status_code == 200, response.text
    pending = Proposal.model_validate(response.json())
    endpoint = f"{ROOT}/proposals/{pending.id}/review"
    own = await client.post(endpoint, json={"decision": "approved"})
    assert (own.status_code, own.json()) == (403, {"detail": "You proposed this change"})
    await role(settings, "viewer")
    no_team = {"detail": "Ask a system admin to assign you to a Team."}
    proposed = await client.post(f"{ROOT}/proposals", json=request.model_dump(mode="json"))
    assert (proposed.status_code, proposed.json()) == (403, no_team)
    reviewed = await client.post(endpoint, json={"decision": "approved"})
    assert (reviewed.status_code, reviewed.json()) == (403, no_team)
    await role(settings, "reviewer")
    own = await client.post(endpoint, json={"decision": "approved"})
    assert (own.status_code, own.json()) == (403, {"detail": "You proposed this change"})
    # When the approver approves and retries the exact decision.
    approver = org_fixture.APPROVER_HEADERS
    first = await client.post(endpoint, json={"decision": "approved"}, headers=approver)
    duplicate = await client.post(endpoint, json={"decision": "approved"}, headers=approver)
    # Then one decision and one object version increment survive a new read.
    assert first.status_code == duplicate.status_code == 200
    assert first.json() == duplicate.json()
    detail = ObjectDetail.model_validate(
        (await client.get(f"{ROOT}/objects/{request.target_id}")).json()
    )
    assert detail.object.version == 2
    assert len(detail.property_decisions) == 1
    assert detail.property_decisions[0].status == "approved"
    assert detail.property_decisions[0].reviewed_at
    graph_response = await client.post(f"{ROOT}/graph", json={"node_ids": [request.target_id]})
    graph = GraphSlice.model_validate(graph_response.json())
    assert graph.objects == [detail.object]


async def test_later_import_preserves_reviewed_display_and_earlier_citations(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
) -> None:
    # Given an approved displayed value from an imported assertion.
    fixture = await create_people(client, b"id,name,country\n001,Ada,GB\n")
    await approve(client, await finish_preview(client, settings, fixture))
    request = await selection_request(client)
    response = await client.post(f"{ROOT}/proposals", json=request.model_dump(mode="json"))
    pending = Proposal.model_validate(response.json())
    response = await client.post(
        f"{ROOT}/proposals/{pending.id}/review",
        json={"decision": "approved"},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    before = await workspace(client)
    revision_upload = await upload_csv(client, fixture.dataset, b"id,name,country\n001,Ada,TW\n")
    revision = await finish_preview(client, settings, replace(fixture, upload=revision_upload))
    # When another revision is approved.
    await approve(client, revision)
    # Then it adds an assertion without overriding the catalog selection or its history.
    after = await workspace(client)
    assert before.ontology is not None and after.ontology is not None
    assert after.ontology.objects == before.ontology.objects
    assert after.proposals == before.proposals
    assert len(after.ontology.assertions) == 3
    assert sorted(str(a.value) for a in after.ontology.assertions) == ["Ada", "GB", "TW"]
    assert all(source in after.evidence for source in before.evidence)
