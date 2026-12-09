from typing import Final
from uuid import uuid4

import httpx
import pytest
from test_summary_api_support import (
    SUMMARIES,
    SummaryFixture,
    publish_summary,
    ready_summary,
    summary_fixture,
)

from harbor.config import Settings
from harbor.summary_contracts import SummaryVersion

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]
PATH: Final = "/api/dashboards"


async def test_new_publication_badge_preserves_pinned_run(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    pinned = await publish_summary(client, await ready_summary(client, settings, fixture))
    panel_id = str(uuid4())
    response = await client.post(
        PATH,
        json={
            "title": "Overview",
            "request_id": str(uuid4()),
            "panels": [
                {
                    "id": panel_id,
                    "title": "Countries",
                    "kind": "summary_table",
                    "summary_id": pinned.summary_id,
                    "run_id": pinned.id,
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    endpoint = f"{PATH}/{response.json()['dashboard_id']}/versions/1/panels/{panel_id}"
    duplicate = await publish_summary(client, await ready_summary(client, settings, fixture))
    assert duplicate.publication_id == pinned.id
    assert (await client.get(endpoint)).json()["newer_run_id"] is None
    response = await client.post(
        f"{SUMMARIES}/{fixture.summary.id}/versions",
        json={
            "dataset_id": fixture.definition.dataset_id,
            "group_by": [],
            "measures": [{"op": "count", "name": "Rows"}],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    newer_fixture = SummaryFixture(
        fixture.summary, SummaryVersion.model_validate(response.json()), fixture.revision
    )
    ready = await ready_summary(client, settings, newer_fixture)
    assert (await client.get(endpoint)).json()["newer_run_id"] is None
    newer = await publish_summary(client, ready)
    resolved = (await client.get(endpoint)).json()
    assert resolved["run"]["id"] == pinned.id
    assert resolved["newer_run_id"] == newer.id
    assert resolved["definition"]["version"] == fixture.definition.version


async def test_count_bar_resolves_and_rejects_currency_or_unknown_measure(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    run = await publish_summary(client, await ready_summary(client, settings, fixture))
    panel = {
        "id": str(uuid4()),
        "title": "Countries",
        "kind": "summary_bar",
        "summary_id": run.summary_id,
        "run_id": run.id,
        "measure": "Rows",
        "currency": None,
    }
    request = {"title": "Overview", "request_id": str(uuid4()), "panels": [panel]}
    response = await client.post(PATH, json=request)
    assert response.status_code == 201, response.text
    endpoint = f"{PATH}/{response.json()['dashboard_id']}/versions/1/panels/{panel['id']}"
    resolved = (await client.get(endpoint)).json()
    assert resolved["status"] == "available"
    assert resolved["run"]["result"]["input_rows"] == 2
    for changed in [{**panel, "currency": "USD"}, {**panel, "measure": "Unknown"}]:
        response = await client.post(
            PATH,
            json={
                **request,
                "request_id": str(uuid4()),
                "panels": [changed],
            },
        )
        assert response.status_code == 422
