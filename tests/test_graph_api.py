from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy import select
from test_objects import seed

from harbor.config import Settings
from harbor.database import Database
from harbor.graph_views import GraphViewRow

pytestmark = pytest.mark.anyio


async def test_expansion_returns_typed_source_backed_links(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a synthetic workspace with typed objects.
    await seed(client, settings)
    # When a reviewer expands a shipment.
    response = await client.post("/api/graph", json={"node_ids": ["S001"], "expand_id": "S001"})
    # Then the graph includes only supported links between returned objects.
    assert response.status_code == 200
    graph = response.json()
    ids = {node["id"] for node in graph["objects"]}
    assert "S001" in ids and len(ids) > 1
    assert graph["links"]
    assert all(
        link["source_id"] in ids and link["target_id"] in ids and link["evidence_ids"]
        for link in graph["links"]
    )


async def test_analysis_reports_a_source_backed_path(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a populated workspace.
    await seed(client, settings)
    # When the deterministic analysis connects two shipments.
    response = await client.post(
        "/api/graph/analyze",
        json={"source_id": "S001", "target_id": "S002", "max_hops": 4},
    )
    # Then every hop has an authoritative link identifier.
    assert response.status_code == 200
    result = response.json()
    assert result["status"] == "found"
    assert result["path_ids"][0] == "S001" and result["path_ids"][-1] == "S002"
    assert len(result["edge_ids"]) == len(result["path_ids"]) - 1


async def test_analysis_can_ignore_link_direction(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a populated workspace and the same pair searched both ways.
    await seed(client, settings)
    url = "/api/graph/analyze"
    pair = {"source_id": "S001", "target_id": "S002", "max_hops": 4}
    directed = (await client.post(url, json=pair)).json()
    # When direction is ignored.
    response = await client.post(url, json={**pair, "follow_direction": False})
    # Then a path is found that is never longer than the directed one.
    assert response.status_code == 200
    either = response.json()
    assert either["status"] == "found"
    assert either["path_ids"][0] == "S001" and either["path_ids"][-1] == "S002"
    assert len(either["edge_ids"]) <= len(directed["edge_ids"])


async def test_saved_view_is_versioned_and_does_not_change_the_workspace(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a presentation view and an unchanged workspace version.
    await seed(client, settings)
    before = (await client.get("/api/workspace")).json()
    url = f"/api/graph/views/{uuid4()}"
    payload = {
        "name": "Shipment review",
        "expected_version": 0,
        "state": {"nodes": [{"id": "S001", "x": 20, "y": 40, "pinned": True}]},
    }
    # When saving a new view.
    saved = await client.put(url, json=payload)
    # Then the view is durable, stale overwrite fails, and evidence is untouched.
    assert saved.status_code == 200
    assert saved.json()["version"] == 1
    assert (await client.get(url)).json() == saved.json()
    assert (await client.put(url, json=payload)).status_code == 409
    assert (await client.get("/api/workspace")).json() == before


@pytest.mark.parametrize(
    "suffix,payload",
    [
        ("graph", {"node_ids": ["absent-object"]}),
        ("graph/analyze", {"source_id": "absent-object", "target_id": "S001"}),
        (
            "graph/analyze",
            {"source_id": "absent-object", "target_id": "S001", "follow_direction": False},
        ),
    ],
)
async def test_graph_denies_absent_objects(
    client: httpx.AsyncClient, suffix: str, payload: dict[str, str | list[str]]
) -> None:
    # Given an authenticated user without the requested object.
    # When a graph query asks for that object.
    response = await client.post(f"/api/{suffix}", json=payload)
    # Then no object information is disclosed.
    assert response.status_code == 404


async def test_graph_denies_anonymous_reads(client: httpx.AsyncClient) -> None:
    # Given no identity.
    # When requesting the graph.
    response = await client.post(
        "/api/graph",
        json={"node_ids": []},
        headers={"Authorization": ""},
    )
    # Then authentication is required.
    assert response.status_code == 401


async def test_views_are_private_even_for_reviewers(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a saved layout owned by another member.
    database = Database(settings)
    view_id = str(uuid4())
    try:
        async with database.sessions.begin() as session:
            session.add(
                GraphViewRow(
                    user_id="other-user",
                    id=view_id,
                    name="Private layout",
                    version=1,
                    payload={"nodes": []},
                )
            )
        # When the local reviewer requests it by its exact identifier.
        response = await client.get(f"/api/graph/views/{view_id}")
        # Then neither direct reads nor enumeration disclose the other user's layout.
        assert response.status_code == 404
        assert (await client.get("/api/graph/views")).json() == []
        denied = await client.delete(f"/api/graph/views/{view_id}?expected_version=1")
        assert denied.status_code == 404
        async with database.sessions() as session:
            assert await session.scalar(select(GraphViewRow.name)) == "Private layout"
    finally:
        await database.close()


async def test_presentation_and_runs_need_an_active_team(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a seeded workspace and a user without a Team.
    await seed(client, settings)
    no_team = {"detail": "Ask a system admin to assign you to a Team."}
    view = {"name": "Own layout", "expected_version": 0, "state": {"nodes": []}}
    run = {"question": "Who signed the manifest?", "mode": "evidence_search"}
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.revoke_member(session, "local-developer")
        # When she saves her own empty layout and queues an investigation.
        saved = await client.put(f"/api/graph/views/{uuid4()}", json=view)
        queued = await client.post("/api/runs", json=run)
        # Then both are refused until she has a Team.
        assert (saved.status_code, saved.json()) == (403, no_team)
        assert (queued.status_code, queued.json()) == (403, no_team)
        # When she joins a read-only Team.
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, "local-developer", "investigator")
        saved = await client.put(f"/api/graph/views/{uuid4()}", json=view)
        queued = await client.post("/api/runs", json=run)
        # Then she saves her own view and queues her own investigation.
        assert saved.status_code == 200, saved.text
        assert queued.status_code == 202, queued.text
    finally:
        await database.close()


async def test_view_rejects_nonfinite_positions_and_absent_nodes(
    client: httpx.AsyncClient,
) -> None:
    # Given invalid client-owned presentation input.
    url = f"/api/graph/views/{uuid4()}"
    # When the input names an absent object or invalid numeric position.
    absent = await client.put(
        url,
        json={
            "name": "Invalid",
            "expected_version": 0,
            "state": {"nodes": [{"id": "absent", "x": 0, "y": 0}]},
        },
    )
    numeric = await client.put(
        url,
        json={
            "name": "Invalid",
            "expected_version": 0,
            "state": {"nodes": [{"id": "absent", "x": "NaN", "y": 0}]},
        },
    )
    # Then neither can be persisted.
    assert absent.status_code == 404 and numeric.status_code == 422


async def test_analysis_lists_every_minimal_path(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a populated workspace.
    await seed(client, settings)
    # When two shipments are connected.
    response = await client.post(
        "/api/graph/analyze",
        json={"source_id": "S001", "target_id": "S002", "max_hops": 4},
    )
    # Then every minimal path is listed, the first being the reported path.
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["status"] == "found"
    assert result["paths"]
    assert result["paths"][0] == {"path_ids": result["path_ids"], "edge_ids": result["edge_ids"]}
    for path in result["paths"]:
        assert len(path["edge_ids"]) == len(result["edge_ids"])
        assert len(path["path_ids"]) == len(path["edge_ids"]) + 1
        assert path["path_ids"][0] == "S001" and path["path_ids"][-1] == "S002"


async def test_slice_gives_every_returned_object_a_degree(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a populated workspace.
    await seed(client, settings)
    # When a shipment is expanded.
    response = await client.post("/api/graph", json={"node_ids": ["S001"], "expand_id": "S001"})
    # Then every returned object has a readable degree of at least its shown links.
    assert response.status_code == 200, response.text
    graph = response.json()
    ids = {node["id"] for node in graph["objects"]}
    assert set(graph["degrees"]) == ids
    for node in ids:
        shown = [link for link in graph["links"] if node in (link["source_id"], link["target_id"])]
        assert graph["degrees"][node] >= len(shown)
