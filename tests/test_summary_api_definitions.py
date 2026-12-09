from typing import Final
from uuid import uuid4

import httpx
import pytest
from test_dataset_support import PREFIX, create_people, finish_preview, workspace
from test_summary_api_support import SUMMARIES, summary_fixture

from harbor.config import Settings
from harbor.summary_contracts import SaveSummaryVersion

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]


async def test_definition_save_rejects_relationship_dataset(client: httpx.AsyncClient) -> None:
    response = await client.post(
        PREFIX,
        json={
            "name": "Employment",
            "kind": "relationship",
            "type_id": "employed",
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201
    dataset_id = response.json()["id"]
    response = await client.post(
        SUMMARIES,
        json={
            "name": "Relationship counts",
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201
    endpoint = f"{SUMMARIES}/{response.json()['id']}/versions"
    before = await workspace(client)
    response = await client.post(
        endpoint,
        json={
            "dataset_id": dataset_id,
            "group_by": [],
            "measures": [{"op": "count", "name": "Rows"}],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 422
    assert (await client.get(endpoint)).json() == []
    assert await workspace(client) == before


async def test_named_summary_request_retry_preserves_identity_and_detects_conflict(
    client: httpx.AsyncClient,
) -> None:
    request = {"name": "Country counts", "request_id": str(uuid4())}
    first = await client.post(SUMMARIES, json=request)
    second = await client.post(SUMMARIES, json=request)
    assert first.status_code == second.status_code == 201
    assert first.json() == second.json()
    changed = await client.post(SUMMARIES, json={**request, "name": "Other"})
    assert changed.status_code == 409
    assert len((await client.get(SUMMARIES)).json()) == 1


async def test_summary_versions_are_immutable_and_request_bound(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    endpoint = f"{SUMMARIES}/{fixture.summary.id}/versions"
    request = fixture.definition.model_dump(
        mode="json", include=set(SaveSummaryVersion.model_fields)
    )
    retry = await client.post(endpoint, json=request)
    assert retry.status_code == 201 and retry.json()["version"] == 1
    changed = await client.post(endpoint, json={**request, "group_by": []})
    assert changed.status_code == 409
    second = await client.post(
        endpoint, json={**request, "group_by": [], "request_id": str(uuid4())}
    )
    assert second.status_code == 201 and second.json()["version"] == 2
    original = await client.get(endpoint + "/1")
    assert original.status_code == 200 and original.json() == fixture.definition.model_dump(
        mode="json"
    )
    assert (await client.put(endpoint + "/1", json=request)).status_code == 405
    assert (await client.delete(endpoint + "/1")).status_code == 405


async def test_summary_preview_rejects_unapproved_input_revision(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    dataset = await create_people(client)
    revision = await finish_preview(client, settings, dataset)
    endpoint = f"{SUMMARIES}/{fixture.summary.id}"
    response = await client.post(
        endpoint + "/versions",
        json={
            "dataset_id": dataset.dataset.id,
            "group_by": [],
            "measures": [{"op": "count", "name": "Rows"}],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201
    before = await workspace(client)
    response = await client.post(
        endpoint + "/runs",
        json={
            "definition_version": response.json()["version"],
            "input_revision_id": revision.id,
            "expected_version": before.meta.version,
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 409
    assert (await client.get(endpoint + "/runs")).json() == []
    assert await workspace(client) == before
