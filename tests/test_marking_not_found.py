from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import httpx
import pytest
from marking_seed import CANARY, CANARY_TEXT, INVESTIGATOR, Canary, plant_canary
from object_set_seed import user_client

from harbor.config import Settings

pytestmark = pytest.mark.anyio
API = "/api"


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    return await plant_canary(client, settings)


@pytest.fixture
async def investigator(settings: Settings, canary: Canary) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, INVESTIGATOR) as other:
        yield other


async def same(
    client: httpx.AsyncClient, method: str, path: str, hidden: Any, missing: Any
) -> httpx.Response:
    first = await client.request(method, path, json=hidden)
    second = await client.request(method, path, json=missing)
    assert (first.status_code, first.text) == (second.status_code, second.text), path
    return first


async def test_proposals_cannot_probe_hidden_evidence(
    client: httpx.AsyncClient, investigator: httpx.AsyncClient, canary: Canary
) -> None:
    version = (await investigator.get(f"{API}/workspace")).json()["meta"]["version"]

    def task(evidence_id: str, quote: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "title": "Check",
            "action": "create_task",
            "expected_version": version,
            "evidence_ids": [evidence_id],
            "idempotency_key": str(uuid4()),
        }
        return body | ({"quote": quote} if quote else {})

    cited = await same(investigator, "POST", f"{API}/proposals", task(CANARY), task("E-404"))
    assert (cited.status_code, cited.json()["detail"]) == (
        422,
        "Evidence reference not found",
    )
    quoted = await same(
        investigator,
        "POST",
        f"{API}/proposals",
        task(CANARY, CANARY_TEXT),
        task("E-404", CANARY_TEXT),
    )
    assert quoted.status_code == 422
    allowed = await client.post(f"{API}/proposals", json=task(CANARY, CANARY_TEXT))
    assert allowed.status_code == 200, allowed.text


async def test_validation_cannot_probe_hidden_records(
    client: httpx.AsyncClient, investigator: httpx.AsyncClient, canary: Canary
) -> None:
    detail = (await client.get(f"{API}/objects/{canary.object_id}")).json()
    record = detail["object"]
    hidden_source = record | {"id": "CANDIDATE"}
    missing_source = record | {
        "id": "CANDIDATE",
        "source": record["source"] | {"evidence_id": "E-404"},
    }
    response = await same(
        investigator, "POST", f"{API}/objects/validate", hidden_source, missing_source
    )
    assert response.status_code == 422
    host = (await client.get(f"{API}/objects/{canary.host_object_id}")).json()
    link = next(item for item in host["links"] if item["id"] == canary.link_id)
    plain = next(item for item in host["links"] if item["id"] != canary.link_id)
    marked = link | {"id": "CANDIDATE-LINK"}
    await same(
        investigator,
        "POST",
        f"{API}/links/validate",
        marked,
        marked | {"evidence_ids": ["E-404"]},
    )
    moved = plain | {"id": "CANDIDATE-LINK", "source_id": canary.object_id}
    ended = await same(
        investigator,
        "POST",
        f"{API}/links/validate",
        moved,
        moved | {"source_id": "NOT-AN-OBJECT"},
    )
    assert ended.status_code == 422
    assert (await client.post(f"{API}/objects/validate", json=hidden_source)).status_code == 200


async def test_object_reads_answer_hidden_like_missing(
    investigator: httpx.AsyncClient, canary: Canary
) -> None:
    for suffix in ("", "/history"):
        hidden = await investigator.get(f"{API}/objects/{canary.object_id}{suffix}")
        missing = await investigator.get(f"{API}/objects/NOT-AN-OBJECT{suffix}")
        assert (hidden.status_code, hidden.text) == (missing.status_code, missing.text)
        assert hidden.status_code == 404
