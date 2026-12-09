from uuid import uuid4

import httpx
import org_fixture
import pytest
from test_dataset_support import PREFIX, DatasetFixture, approve, finish_preview, upload_csv
from test_type_effective_version import change, person_properties

from harbor.config import Settings
from harbor.dataset_contracts import Dataset, MappingVersion

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
API = "/api"
EMPLOYMENT = {
    "id": "record_org",
    "label": "Record organisation",
    "parameters": [{"name": "name", "label": "Name", "kind": "text"}],
    "edits": [{"op": "create_object", "type": "organization", "name": "$name"}],
    "evidence": {"min_sources": 1, "quote_required": True},
}


async def status(
    client: httpx.AsyncClient, type_id: str, value: str, kind: str = "object"
) -> httpx.Response:
    registry = (await client.get(f"{API}/types")).json()
    entry = next(e for e in registry[f"{kind}_types"] if e["id"] == type_id)
    version = (await client.get(f"{API}/workspace")).json()["meta"]["version"]
    return await client.post(
        f"{API}/proposals",
        json={
            "title": "Status",
            "action": "change_type",
            "idempotency_key": str(uuid4()),
            "expected_version": version,
            "evidence_ids": [],
            "type_change": {
                "subject": "status",
                "type_kind": kind,
                "type_id": type_id,
                "base_version": entry["latest_version"],
                "status": value,
                "reason": "Lifecycle",
            },
        },
    )


async def set_status(client: httpx.AsyncClient, type_id: str, value: str) -> None:
    proposed = await status(client, type_id, value)
    assert proposed.status_code == 200, proposed.text
    reviewed = await client.post(
        f"{API}/proposals/{proposed.json()['id']}/review",
        json={"decision": "approved"},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert reviewed.status_code == 200, reviewed.text


async def organizations(client: httpx.AsyncClient, settings: Settings) -> DatasetFixture:
    dataset = Dataset.model_validate(
        (
            await client.post(
                PREFIX,
                json={
                    "name": "Organizations",
                    "kind": "object",
                    "type_id": "organization",
                    "request_id": str(uuid4()),
                },
            )
        ).json()
    )
    mapping = MappingVersion.model_validate(
        (
            await client.post(
                f"{PREFIX}/{dataset.id}/mappings",
                json={
                    "source_id_field": "id",
                    "display_name_field": "name",
                    "request_id": str(uuid4()),
                },
            )
        ).json()
    )
    upload = await upload_csv(client, dataset, b"id,name\norg1,Acme\n")
    fixture = DatasetFixture(dataset, mapping, upload)
    await approve(client, await finish_preview(client, settings, fixture))
    return fixture


async def test_deprecated_type_blocks_new_uses_only(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    existing = await organizations(client, settings)
    saved = await client.post(
        f"{API}/action-types/record_org/versions",
        json={"request_id": str(uuid4()), "definition": EMPLOYMENT},
    )
    assert saved.status_code == 201, saved.text
    query = {"set": {"kind": "base", "types": ["organization"]}, "limit": 10}
    stored = await client.put(
        f"{API}/object-sets/saved/{uuid4()}",
        json={"name": "Organisations", "set": query["set"]},
    )
    assert stored.status_code == 200, stored.text
    await set_status(client, "organization", "deprecated")
    created = await client.post(
        PREFIX,
        json={
            "name": "More",
            "kind": "object",
            "type_id": "organization",
            "request_id": str(uuid4()),
        },
    )
    assert (created.status_code, created.json()) == (422, {"detail": "This type is deprecated"})
    version = (await client.get(f"{API}/workspace")).json()["meta"]["version"]
    proposal = await client.post(
        f"{API}/proposals",
        json={
            "title": "New org",
            "action": "create_object",
            "parameters": {"object_type": "organization", "name": "X"},
            "expected_version": version,
            "evidence_ids": [],
            "idempotency_key": str(uuid4()),
        },
    )
    assert proposal.status_code == 422
    upload = await upload_csv(client, existing.dataset, b"id,name\norg1,Acme\norg2,Beta\n")
    revision = await finish_preview(
        client, settings, DatasetFixture(existing.dataset, existing.mapping, upload)
    )
    assert revision.status == "ready", revision
    await approve(client, revision)
    page = (await client.post(f"{API}/object-sets/query", json=query)).json()
    assert page["total"] == 2
    saved_sets = (await client.get(f"{API}/object-sets/saved")).json()
    assert [s["stale"] for s in saved_sets] == [False]
    activated = await client.post(
        f"{API}/action-types/record_org/activation",
        json={"request_id": str(uuid4()), "version": 1, "expected_active_version": None},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert activated.status_code == 409
    assert activated.json()["detail"].startswith("This version no longer fits the current types")
    fields = (await client.get(f"{API}/object-sets/fields")).json()
    assert (
        next(t for t in fields["object_types"] if t["id"] == "organization")["status"]
        == "deprecated"
    )


async def test_status_transitions(client: httpx.AsyncClient, dataset_lab: None) -> None:
    await set_status(client, "organization", "deprecated")
    back = await status(client, "organization", "experimental")
    assert back.status_code == 422
    same = await status(client, "organization", "deprecated")
    assert (same.status_code, same.json()) == (409, {"detail": "No change"})
    await set_status(client, "organization", "active")
    registry = (await client.get(f"{API}/types")).json()
    assert (
        next(e for e in registry["object_types"] if e["id"] == "organization")["status"] == "active"
    )
    audit = (await client.get(f"{API}/workspace")).json()["audit"]
    assert any(
        e["operation"] == "type.approved"
        and e["target_id"] == "object:organization deprecated→active"
        for e in audit
    )


async def test_retired_properties_are_listed_and_refused_in_new_action_types(
    client: httpx.AsyncClient, dataset_lab: None
) -> None:
    properties = [
        {**p, "deprecated": p["name"] == "country"} for p in await person_properties(client)
    ]
    await change(client, "object", "person", {"properties": properties})
    fields = (await client.get(f"{API}/object-sets/fields")).json()
    person = next(t for t in fields["object_types"] if t["id"] == "person")
    assert {p["name"]: p["deprecated"] for p in person["properties"]} == {
        "country": True,
        "metadata": False,
    }
    definition = {
        **EMPLOYMENT,
        "id": "record_person",
        "edits": [
            {
                "op": "create_object",
                "type": "person",
                "name": "$name",
                "properties": {"country": "GB"},
            }
        ],
    }
    response = await client.post(
        f"{API}/action-types/record_person/versions",
        json={"request_id": str(uuid4()), "definition": definition},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["path"] == "definition.edits.0.properties.country"
