from typing import Final
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete
from test_dataset_support import role
from test_summary_api_support import publish_summary, ready_summary, summary_fixture

from harbor.config import Settings
from harbor.dashboard_contracts import CreateDashboard, SummaryTablePanel
from harbor.database import Database
from harbor.ontology_rows import ObjectRow
from harbor.summary_rows import SummaryRunRow

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]
PATH: Final = "/api/dashboards"


async def test_pinned_run_resolves_for_viewer(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    run = await publish_summary(client, await ready_summary(client, settings, fixture))
    panel = SummaryTablePanel(
        id=str(uuid4()),
        title="Country counts",
        kind="summary_table",
        summary_id=run.summary_id,
        run_id=run.id,
    )
    request = CreateDashboard(title="Overview", panels=(panel,), request_id=uuid4())
    response = await client.post(PATH, json=request.model_dump(mode="json"))
    assert response.status_code == 201, response.text
    endpoint = f"{PATH}/{response.json()['dashboard_id']}/versions/1/panels/{panel.id}"
    await role(settings, "investigator")
    resolved = await client.get(endpoint)
    assert resolved.status_code == 200, resolved.text
    value = resolved.json()
    assert value["status"] == "available" and value["run"]["id"] == run.id
    assert value["definition"]["version"] == 1 and value["newer_run_id"] is None
    assert (await client.get(endpoint.replace(panel.id, str(uuid4())))).status_code == 404


@pytest.mark.parametrize("fault", ["unpublished", "wrong_summary", "tampered_result", "missing"])
async def test_invalid_reference_is_redacted_on_every_read(
    client: httpx.AsyncClient, settings: Settings, fault: str
) -> None:
    fixture = await summary_fixture(client, settings)
    run = await publish_summary(client, await ready_summary(client, settings, fixture))
    panel_id = str(uuid4())
    request = {
        "title": "Overview",
        "request_id": str(uuid4()),
        "panels": [
            {
                "id": panel_id,
                "title": "Secret panel title",
                "kind": "summary_table",
                "summary_id": run.summary_id,
                "run_id": run.id,
            }
        ],
    }
    response = await client.post(PATH, json=request)
    assert response.status_code == 201, response.text
    endpoint = f"{PATH}/{response.json()['dashboard_id']}"
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(SummaryRunRow, run.id)
            assert row
            match fault:
                case "unpublished":
                    altered = run.model_copy(update={"status": "ready"})
                    row.payload_json = altered.model_dump_json()
                case "wrong_summary":
                    altered = run.model_copy(update={"summary_id": "other"})
                    row.payload_json = altered.model_dump_json()
                case "tampered_result":
                    assert run.result
                    changed = run.result.model_copy(update={"input_rows": 999})
                    row.payload_json = run.model_copy(update={"result": changed}).model_dump_json()
                case "missing":
                    await session.delete(row)
    finally:
        await database.close()
    await role(settings, "investigator")
    for suffix in ["", "/versions/1", "/versions"]:
        response = await client.get(endpoint + suffix)
        assert response.status_code == 200
        assert "Secret panel title" not in response.text
        assert run.id not in response.text and "unavailable" not in response.text.lower()
    response = await client.get(endpoint + f"/versions/1/panels/{panel_id}")
    unknown = await client.get(endpoint + f"/versions/1/panels/{uuid4()}")
    assert (response.status_code, response.json()) == (404, {"detail": "Dashboard panel not found"})
    assert response.content == unknown.content
    await role(settings, "reviewer")
    assert (
        await client.post(PATH, json={**request, "request_id": str(uuid4())})
    ).status_code == 422


async def test_summary_save_requires_same_summary_and_published_run(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    run = await ready_summary(client, settings, fixture)
    panel = {
        "id": str(uuid4()),
        "title": "Counts",
        "kind": "summary_table",
        "summary_id": run.summary_id,
        "run_id": run.id,
    }
    request = {"title": "Overview", "panels": [panel], "request_id": str(uuid4())}
    assert (await client.post(PATH, json=request)).status_code == 422
    await publish_summary(client, run)
    request["panels"] = [{**panel, "summary_id": "other"}]
    assert (await client.post(PATH, json=request)).status_code == 422


async def test_graph_requires_nodes_and_filters_missing_on_read(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    run = await ready_summary(client, settings, fixture)
    ids = [source.record_id for source in run.source_rows]
    panel = {
        "id": str(uuid4()),
        "title": "Network",
        "kind": "graph_link",
        "state": {"nodes": [{"id": node, "x": index, "y": 0} for index, node in enumerate(ids)]},
    }
    request = {"title": "Overview", "panels": [panel], "request_id": str(uuid4())}
    response = await client.post(PATH, json=request)
    assert response.status_code == 201, response.text
    endpoint = f"{PATH}/{response.json()['dashboard_id']}/versions/1"
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await session.execute(delete(ObjectRow).where(ObjectRow.id == ids[0]))
    finally:
        await database.close()
    resolved = (await client.get(endpoint + f"/panels/{panel['id']}")).json()
    assert (resolved["status"], resolved["message"]) == ("available", None)
    assert "unavailable_node_ids" not in resolved
    assert [node["id"] for node in resolved["graph"]["nodes"]] == ids[1:]
    read = (await client.get(endpoint)).json()
    assert [node["id"] for node in read["panels"][0]["state"]["nodes"]] == ids[1:]
    assert (
        await client.post(PATH, json={**request, "request_id": str(uuid4())})
    ).status_code == 422


async def test_empty_graph_is_not_shareable(client: httpx.AsyncClient) -> None:
    response = await client.post(
        PATH,
        json={
            "title": "Overview",
            "request_id": str(uuid4()),
            "panels": [
                {
                    "id": str(uuid4()),
                    "title": "Network",
                    "kind": "graph_link",
                    "state": {},
                }
            ],
        },
    )
    assert response.status_code == 422
