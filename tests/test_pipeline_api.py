from uuid import uuid4

import httpx
import pytest
from test_dataset_support import role

from harbor.config import Settings
from harbor.pipeline_contracts import Pipeline

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
PIPELINES = "/api/pipelines"


async def test_pipeline_versions_are_immutable_scoped_and_idempotent(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    payload = {"name": "Normalize people", "request_id": str(uuid4())}
    response = await client.post(PIPELINES, json=payload)
    assert response.status_code == 201, response.text
    pipeline = response.json()
    assert (await client.post(PIPELINES, json=payload)).json() == pipeline
    assert (await client.post(PIPELINES, json={**payload, "name": "Different"})).status_code == 409
    url = f"{PIPELINES}/{pipeline['id']}/versions"
    version = {
        "steps": [{"op": "trim", "field": "name", "output": "clean_name"}],
        "request_id": str(uuid4()),
    }
    first = await client.post(url, json=version)
    assert first.status_code == 201, first.text
    assert first.json()["version"] == 1
    assert (await client.post(url, json=version)).json() == first.json()
    second = await client.post(url, json={**version, "request_id": str(uuid4())})
    assert second.json()["version"] == 2
    assert (await client.get(f"{url}/1")).json() == first.json()
    await role(settings, "viewer")
    assert (await client.get(url)).status_code == 403
    assert (await client.post(url, json=version)).status_code == 403
    assert (await client.get(PIPELINES)).status_code == 403


@pytest.mark.usefixtures("dataset_lab")
@pytest.mark.parametrize("version", [0, -1])
async def test_pipeline_version_rejects_nonpositive_path_for_editor(
    client: httpx.AsyncClient, settings: Settings, version: int
) -> None:
    # Given
    await role(settings, "investigator")
    response = await client.post(
        PIPELINES, json={"name": "Version boundary", "request_id": str(uuid4())}
    )
    assert response.status_code == 201, response.text
    pipeline = Pipeline.model_validate(response.json())
    # When
    response = await client.get(f"{PIPELINES}/{pipeline.id}/versions/{version}")
    # Then
    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"] == ["path", "version"]
    assert response.json()["detail"][0]["type"] == "greater_than_equal"
