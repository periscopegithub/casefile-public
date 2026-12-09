from collections.abc import AsyncIterator

import httpx
import pytest
from marking_seed import INVESTIGATOR, Canary, plant_canary
from object_set_seed import user_client

from harbor.auth import Identity
from harbor.config import Settings
from harbor.dashboard_contracts import GraphLinkPanel
from harbor.dashboard_resolution import resolve_panel
from harbor.database import Database
from harbor.dataset_records import IngestionSession
from harbor.graph_contracts import GraphViewState
from harbor.ontology_rows import LinkRow
from harbor.ontology_writes import Cause, delete_records
from harbor.source_policy import visibility_for
from harbor.store import load_workspace

pytestmark = pytest.mark.anyio
API = "/api"


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    return await plant_canary(client, settings)


@pytest.fixture
async def investigator(settings: Settings, canary: Canary) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, INVESTIGATOR) as other:
        yield other


async def same(client: httpx.AsyncClient, hidden: str, unknown: str) -> httpx.Response:
    first, second = await client.get(API + hidden), await client.get(API + unknown)
    assert (first.status_code, first.text) == (second.status_code, second.text)
    return first


async def test_the_ontology_follows_the_viewer(
    client: httpx.AsyncClient, investigator: httpx.AsyncClient, settings: Settings
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            ontology = (await load_workspace(session)).ontology
            assert ontology is not None
            unfiltered = ontology.model_dump(mode="json")
    finally:
        await database.close()
    assert (await client.get(f"{API}/ontology")).json() == unfiltered
    seen = await investigator.get(f"{API}/ontology")
    assert seen.status_code == 200
    assert "CANARY" not in seen.text
    assert len(seen.json()["objects"]) == len(unfiltered["objects"]) - 1


async def test_history_and_lineage_leave_out_marked_versions(
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    canary: Canary,
    settings: Settings,
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            link = await session.get(LinkRow, canary.link_id)
            assert link is not None
            endpoint = link.payload["source_id"]
    finally:
        await database.close()
    for object_id, record in (
        (canary.host_object_id, canary.assertion_id),
        (endpoint, canary.link_id),
    ):
        held = (await client.get(f"{API}/objects/{object_id}/history")).json()
        assert record in {v["record_id"] for v in held}
        seen = await investigator.get(f"{API}/objects/{object_id}/history")
        assert seen.status_code == 200
        assert record not in {v["record_id"] for v in seen.json()}
        assert "CANARY" not in seen.text
    path = f"/objects/{canary.host_object_id}/assertions/{{}}/lineage"
    hidden = await same(investigator, path.format(canary.assertion_id), path.format("A-NOPE"))
    assert hidden.status_code == 404
    lineage = await client.get(API + path.format(canary.assertion_id))
    assert lineage.status_code == 200


async def test_a_deleted_marked_object_has_no_history_for_the_uncleared(
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    canary: Canary,
    settings: Settings,
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await delete_records(
                session, "object", [canary.object_id], Cause("test", "setup", "delete")
            )
    finally:
        await database.close()
    assert (await client.get(f"{API}/objects/{canary.object_id}/history")).status_code == 200
    hidden = await same(
        investigator, f"/objects/{canary.object_id}/history", "/objects/OBJ-NOPE/history"
    )
    assert hidden.status_code == 404


async def test_graph_panels_show_only_the_nodes_the_reader_sees(
    settings: Settings, canary: Canary
) -> None:
    # Given a graph panel naming the canary object, hidden from the investigator, and its host
    panel = GraphLinkPanel.model_validate(
        {
            "id": "6f1c2a52-8f0b-4c55-9b55-0f4a1c9e2b10",
            "title": "Canary graph",
            "kind": "graph_link",
            "state": GraphViewState.model_validate(
                {
                    "nodes": [
                        {"id": canary.object_id, "x": 0, "y": 0},
                        {"id": canary.host_object_id, "x": 1, "y": 1},
                    ],
                    "hidden_ids": [canary.object_id],
                }
            ).model_dump(),
        }
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            workspace = await load_workspace(session, ontology=False)
            user = Identity(id=INVESTIGATOR)
            scope = IngestionSession(
                session,
                settings,
                user,
                workspace,
                await visibility_for(session, user),
            )
            # When it is resolved for the investigator
            resolved = await resolve_panel(scope, panel)
    finally:
        await database.close()
    # Then it is available with the host alone, and nothing hints at the hidden node (D-13)
    assert (resolved.status, resolved.message) == ("available", None)
    assert resolved.graph is not None
    assert [node.id for node in resolved.graph.nodes] == [canary.host_object_id]
    assert resolved.graph.hidden_ids == []
    assert canary.object_id not in resolved.model_dump_json()
    assert "unavailable_node_ids" not in resolved.model_dump()
