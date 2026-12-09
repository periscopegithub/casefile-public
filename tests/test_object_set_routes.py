from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from object_set_seed import OBJECTS, seed_sets, user_client
from visibility_stubs import deny_all

from harbor.config import Settings
from harbor.database import Database
from harbor.org_rules import ACCOUNT_NOT_SET_UP

pytestmark = pytest.mark.anyio
QUERY = "/api/object-sets/query"
OBJECTS_URL = "/api/objects"


@pytest.fixture
async def seeded(settings: Settings) -> AsyncIterator[None]:
    database = Database(settings)
    try:
        await seed_sets(database, {"local-developer": "reviewer", "set-viewer": "investigator"})
    finally:
        await database.close()
    yield


def body(raw: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {"set": raw, **extra}


async def test_members_query_and_page_by_cursor(
    client: httpx.AsyncClient, settings: Settings, seeded: None
) -> None:
    raw = {
        "kind": "base",
        "types": ["person"],
        "filters": [{"property": "age", "op": "range", "gte": 40}],
    }
    first = await client.post(QUERY, json=body(raw, limit=5))
    assert first.status_code == 200, first.text
    page = first.json()
    assert len(page["items"]) == 5 and page["next_cursor"]
    assert page["counts"] == {"person": page["total"]}
    ids = [item["id"] for item in page["items"]]
    cursor = page["next_cursor"]
    while cursor:
        page = (await client.post(QUERY, json=body(raw, limit=5, cursor=cursor))).json()
        ids += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
    assert len(ids) == len(set(ids)) == first.json()["total"]
    async with user_client(settings, "set-viewer") as viewer:
        assert (await viewer.post(QUERY, json=body(raw))).status_code == 200
    async with user_client(settings, "set-outsider") as outsider:
        refused = await outsider.post(QUERY, json=body(raw))
        assert (refused.status_code, refused.json()) == (403, {"detail": ACCOUNT_NOT_SET_UP})
    assert (
        await client.post(QUERY, json=body(raw), headers={"Authorization": ""})
    ).status_code == 401


@pytest.mark.parametrize(
    ("payload", "detail"),
    [
        (
            body({"kind": "base", "filters": [{"property": "nope", "op": "missing"}]}),
            {"path": "set.filters.0.property", "message": "Unknown property nope"},
        ),
        (
            body(
                {
                    "kind": "base",
                    "types": ["person"],
                    "filters": [{"property": "age", "op": "equals", "value": "x"}],
                }
            ),
            {"path": "set.filters.0.value", "message": "Expected integer"},
        ),
        (body({"kind": "base"}, cursor="abc"), "Invalid cursor"),
    ],
)
async def test_bad_queries_explain_themselves(
    client: httpx.AsyncClient, seeded: None, payload: dict[str, Any], detail: Any
) -> None:
    response = await client.post(QUERY, json=payload)
    assert response.status_code == 422
    assert response.json()["detail"] == detail


async def test_deny_all_hides_everything(
    client: httpx.AsyncClient, seeded: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    deny_all(monkeypatch)
    page = (await client.post(QUERY, json=body({"kind": "base"}))).json()
    assert (page["items"], page["total"], page["counts"]) == ([], 0, {})
    listing = (await client.get(OBJECTS_URL)).json()
    assert (listing["items"], listing["total"]) == ([], 0)


async def test_object_list_keeps_its_contract(client: httpx.AsyncClient, seeded: None) -> None:
    page = (await client.get(f"{OBJECTS_URL}?kind=organization&q=north&limit=1&offset=1")).json()
    assert set(page) == {"items", "total", "offset", "limit"}
    assert (page["total"], page["offset"], page["limit"]) == (2, 1, 1)
    assert [item["name"] for item in page["items"]] == ["Northwind"]
    everything = (await client.get(f"{OBJECTS_URL}?limit=100")).json()
    assert everything["total"] == len(OBJECTS)
    assert (await client.get(f"{OBJECTS_URL}?kind=unknown")).json()["total"] == 0


async def test_fields_list_latest_types_and_kinds(
    client: httpx.AsyncClient, settings: Settings, seeded: None
) -> None:
    fields = (await client.get("/api/object-sets/fields")).json()
    person = next(t for t in fields["object_types"] if t["id"] == "person")
    assert {"name": "age", "label": "Age", "kind": "integer", "deprecated": False} in person[
        "properties"
    ]
    assert person["status"] == "active"
    assert [t["id"] for t in fields["link_types"]] == ["employed", "knows", "operates"]
    assert fields["link_types"][0] == {
        "id": "employed",
        "label": "Employed by",
        "directional": True,
        "status": "active",
        "source_label": "",
        "target_label": "",
    }
    async with user_client(settings, "set-outsider") as outsider:
        refused = await outsider.get("/api/object-sets/fields")
        assert (refused.status_code, refused.json()) == (403, {"detail": ACCOUNT_NOT_SET_UP})


async def test_an_over_long_kind_still_returns_an_empty_page(
    client: httpx.AsyncClient, seeded: None
) -> None:
    response = await client.get(f"{OBJECTS_URL}?kind={'k' * 81}")
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0, "offset": 0, "limit": 25}
