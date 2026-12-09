from typing import Any
from uuid import uuid4

import httpx
import pytest
from manual_ontograph_qa_server import Mode, prepare
from sqlalchemy import Select
from sqlalchemy.ext.asyncio import AsyncSession
from test_objects import seed
from visibility_stubs import deny_all, hide_links

from harbor import source_policy
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.graph_contracts import GraphRequest, GraphSlice
from harbor.graph_queries import graph_slice
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.source_policy import ALLOW_ALL, AllowAll, visibility_for

pytestmark = pytest.mark.anyio
API = "/api"


async def test_hidden_objects_are_not_found_by_graph_routes(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(client, settings)
    deny_all(monkeypatch)
    graph = await client.post(f"{API}/graph", json={"node_ids": ["S001"], "expand_id": "S001"})
    assert (graph.status_code, graph.json()["detail"]) == (404, "Object not found")
    analysis = await client.post(
        f"{API}/graph/analyze", json={"source_id": "S001", "target_id": "S002"}
    )
    assert (analysis.status_code, analysis.json()["detail"]) == (404, "Object not found")
    view = await client.put(
        f"{API}/graph/views/{uuid4()}",
        json={
            "name": "Hidden",
            "expected_version": 0,
            "state": {"nodes": [{"id": "S001", "x": 0, "y": 0}]},
        },
    )
    assert view.status_code == 404
    for suffix in ["objects/S001", "objects/S001/history"]:
        detail = await client.get(f"{API}/{suffix}")
        assert (detail.status_code, detail.json()["detail"]) == (404, "Object not found")


async def test_hidden_links_disappear_from_slices_paths_and_detail(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(client, settings)
    visible = (
        await client.post(f"{API}/graph", json={"node_ids": ["S001"], "expand_id": "S001"})
    ).json()
    assert visible["links"] and len(visible["objects"]) > 1
    hide_links(monkeypatch)
    graph = (
        await client.post(f"{API}/graph", json={"node_ids": ["S001"], "expand_id": "S001"})
    ).json()
    assert [node["id"] for node in graph["objects"]] == ["S001"]
    assert (graph["links"], graph["truncated"]) == ([], False)
    analysis = (
        await client.post(f"{API}/graph/analyze", json={"source_id": "S001", "target_id": "S002"})
    ).json()
    assert (analysis["status"], analysis["path_ids"], analysis["common_ids"]) == ("no_path", [], [])
    assert analysis["graph_complete"] is True
    detail = (await client.get(f"{API}/objects/S001")).json()
    assert detail["links"] == [] and detail["object"]["id"] == "S001"


TAN = "cmnytbpu2000hn4d2o3sunyyx"


def touching(graph: GraphSlice, node: str) -> int:
    return sum(node in (link.source_id, link.target_id) for link in graph.links)


async def test_degree_and_source_labels_follow_the_readers_sources(settings: Settings) -> None:
    # Given the Ontograph seed with the D16 org, where ana's Team does not read the MAS tip-off.
    await prepare(settings, Mode.seed, org=True, fixtures=[], summary_input=False)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            # When Tan Wei Ming is expanded for everyone and for ana.
            request = GraphRequest(node_ids=[TAN], expand_id=TAN)
            full = await graph_slice(session, request, ALLOW_ALL)
            ana = await graph_slice(
                session, request, await visibility_for(session, Identity(id="ana"))
            )
    finally:
        await database.close()
    # Then each degree counts exactly the links that reader sees, and ana sees fewer.
    assert not full.truncated and not ana.truncated
    assert full.degrees[TAN] == touching(full, TAN)
    assert ana.degrees[TAN] == touching(ana, TAN)
    assert ana.degrees[TAN] < full.degrees[TAN]
    # And ana's source labels name only the sources she reads.
    assert "seed-mas-tip-off" not in ana.source_labels
    assert ana.source_labels["seed-cnb-surveillance"] == "CNB Surveillance"


class HideS002(AllowAll):
    def objects(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        return statement.where((ObjectRow if table is None else table).id != "S002")

    def links(self, statement: Select[Any], table: Any = None) -> Select[Any]:
        row = LinkRow if table is None else table
        return statement.where(row.source_id != "S002", row.target_id != "S002")


async def test_drop_missing_answers_hidden_and_unknown_ids_alike(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a reader who cannot see S002.
    await seed(client, settings)

    async def visibility(session: AsyncSession, user: Identity) -> HideS002:
        return HideS002()

    monkeypatch.setattr(source_policy, "visibility_for", visibility)
    # When the canvas asks for S001 with a hidden id and with an unknown id, dropping missing ids.
    hidden = await client.post(
        f"{API}/graph", json={"node_ids": ["S001", "S002"], "drop_missing": True}
    )
    unknown = await client.post(
        f"{API}/graph", json={"node_ids": ["S001", "NOPE"], "drop_missing": True}
    )
    # Then both answers are byte-identical and leave S002 out.
    assert hidden.status_code == 200, hidden.text
    assert hidden.content == unknown.content
    assert [node["id"] for node in hidden.json()["objects"]] == ["S001"]
    # And without dropping, or when expanding the hidden id, both are not found.
    for body in (
        {"node_ids": ["S001", "S002"]},
        {"node_ids": ["S001", "NOPE"]},
        {"node_ids": ["S001"], "expand_id": "S002", "drop_missing": True},
    ):
        refused = await client.post(f"{API}/graph", json=body)
        assert (refused.status_code, refused.json()) == (404, {"detail": "Object not found"})


async def test_degree_leaves_out_links_the_reader_cannot_see(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given S001's degree for a reader who sees every link.
    await seed(client, settings)
    body = {"node_ids": ["S001"], "expand_id": "S001"}
    full = (await client.post(f"{API}/graph", json=body)).json()
    hidden_id = next(
        link["id"] for link in full["links"] if "S001" in (link["source_id"], link["target_id"])
    )

    class HideOneLink(AllowAll):
        def links(self, statement: Select[Any], table: Any = None) -> Select[Any]:
            return statement.where((LinkRow if table is None else table).id != hidden_id)

    async def visibility(session: AsyncSession, user: Identity) -> HideOneLink:
        return HideOneLink()

    monkeypatch.setattr(source_policy, "visibility_for", visibility)
    # When a reader who cannot see one of its links expands it.
    partial = (await client.post(f"{API}/graph", json=body)).json()
    # Then that link is left out of S001's degree.
    assert partial["degrees"]["S001"] == full["degrees"]["S001"] - 1
