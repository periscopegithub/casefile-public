import json
from pathlib import Path

import httpx
import pytest
from test_objects import seed

from harbor.config import Settings

pytestmark = pytest.mark.anyio
GOLDEN = Path(__file__).parent / "fixtures" / "object_detail_harbor_ledger.json"


SCHEMA_EVOLUTION = {
    "violations": [],
    "link_violations": {},
    "type_status": "active",
    "value_types": [],
}


async def test_object_detail_matches_the_snapshot_implementation(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    expected = json.loads(GOLDEN.read_text())
    listing = (await client.get("/api/objects?limit=100")).json()
    assert sorted(item["id"] for item in listing["items"]) == sorted(expected)
    for object_id, detail in expected.items():
        response = await client.get(f"/api/objects/{object_id}")
        assert response.status_code == 200
        body = response.json()
        added = {key: body.pop(key) for key in SCHEMA_EVOLUTION}
        assert added == SCHEMA_EVOLUTION, object_id
        # Each candidate records when it was written, which no stored file can know
        recorded = [candidate.pop("recorded_at") for candidate in body["assertions"]]
        assert all(recorded), object_id
        assert body == detail, object_id


async def test_unknown_object_detail_is_not_found(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    response = await client.get("/api/objects/does-not-exist")
    assert (response.status_code, response.json()["detail"]) == (404, "Object not found")
