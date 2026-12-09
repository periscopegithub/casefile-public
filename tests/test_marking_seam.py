from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from marking_seed import CANARY_SOURCE, INVESTIGATOR, Canary, plant_canary
from object_set_seed import user_client
from sqlalchemy import select

from harbor import source_policy
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import LinkRecord
from harbor.ontology_rows import LinkRow
from harbor.ontology_writes import Cause, add_links
from harbor.source_policy import ALLOW_ALL, SourcePolicy

pytestmark = pytest.mark.anyio
API = "/api"


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    planted = await plant_canary(client, settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            template = (
                await session.scalars(select(LinkRow).where(LinkRow.id != planted.link_id))
            ).first()
            assert template is not None
            link = LinkRecord.model_validate(template.payload)
            await add_links(
                session,
                [
                    link.model_copy(
                        update={
                            "id": "ENDPOINT-LINK",
                            "source_id": planted.object_id,
                            "data_source_id": "",
                        }
                    )
                ],
                Cause("test", "setup", "endpoint"),
                validated=True,
            )
    finally:
        await database.close()
    return planted


@pytest.fixture
async def investigator(settings: Settings, canary: Canary) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, INVESTIGATOR) as other:
        yield other


async def query(client: httpx.AsyncClient, raw: dict[str, Any]) -> dict[str, Any]:
    response = await client.post(f"{API}/object-sets/query", json={"set": raw, "limit": 100})
    assert response.status_code == 200, response.text
    return response.json()


async def test_objects_links_and_counts_follow_markings(
    client: httpx.AsyncClient, investigator: httpx.AsyncClient, canary: Canary
) -> None:
    everything = await query(client, {"kind": "base"})
    visible = await query(investigator, {"kind": "base"})
    assert everything["total"] - visible["total"] == 1
    assert canary.object_id not in {item["id"] for item in visible["items"]}
    assert sum(visible["counts"].values()) == visible["total"]
    hidden = await investigator.get(f"{API}/objects/{canary.object_id}")
    missing = await investigator.get(f"{API}/objects/NOT-AN-OBJECT")
    assert (hidden.status_code, hidden.json()) == (missing.status_code, missing.json())
    host = (await investigator.get(f"{API}/objects/{canary.host_object_id}")).json()
    assert canary.assertion_id not in {a["id"] for a in host["assertions"]}
    assert not {canary.link_id, "ENDPOINT-LINK"} & {link["id"] for link in host["links"]}
    graph = (
        await investigator.post(
            f"{API}/graph",
            json={"node_ids": [canary.host_object_id], "expand_id": canary.host_object_id},
        )
    ).json()
    ids = {node["id"] for node in graph["objects"]}
    assert canary.object_id not in ids
    assert not {canary.link_id, "ENDPOINT-LINK"} & {link["id"] for link in graph["links"]}
    blocked = await investigator.post(
        f"{API}/graph", json={"node_ids": [canary.object_id], "expand_id": None}
    )
    assert blocked.status_code == 404


async def test_hidden_anchors_answer_like_missing_ones(
    client: httpx.AsyncClient, investigator: httpx.AsyncClient, canary: Canary
) -> None:
    detail = (await client.get(f"{API}/objects/{canary.object_id}")).json()
    link_type = next(link["type_id"] for link in detail["links"] if link["id"] == "ENDPOINT-LINK")

    def linked(object_id: str) -> dict[str, Any]:
        return {"kind": "base", "linked_to": [{"link_type": link_type, "object_id": object_id}]}

    assert (await query(client, linked(canary.object_id)))["total"] >= 1
    hidden = await investigator.post(
        f"{API}/object-sets/query", json={"set": linked(canary.object_id), "limit": 5}
    )
    missing = await investigator.post(
        f"{API}/object-sets/query", json={"set": linked("NOT-AN-OBJECT"), "limit": 5}
    )
    assert hidden.status_code == 200
    assert (hidden.status_code, hidden.text) == (missing.status_code, missing.text)
    around = await query(
        investigator, {"kind": "around", "of": {"kind": "base", "q": "Canary 7f3e object"}}
    )
    assert around["total"] == 0


async def test_holders_of_every_marking_get_the_fast_path(
    settings: Settings, canary: Canary
) -> None:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            holder = await source_policy.visibility_for(session, Identity(id="local-developer"))
            other = await source_policy.visibility_for(session, Identity(id=INVESTIGATOR))
        assert holder is ALLOW_ALL
        assert isinstance(other, SourcePolicy) and CANARY_SOURCE not in other.readable
        assert other.allows([])
        assert not other.allows([CANARY_SOURCE])
    finally:
        await database.close()
