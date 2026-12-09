import httpx
import pytest
from sqlalchemy import select
from test_objects import seed

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_rows import LinkRow, ObjectRow

pytestmark = pytest.mark.anyio
GRAPH = "/api/graph"


async def add_rows(
    settings: Settings, objects: list[str], links: list[tuple[str, str, str]]
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            template = await session.get(ObjectRow, "S001")
            link = (await session.scalars(select(LinkRow).limit(1))).one()
            assert template is not None
            for object_id in objects:
                payload = {**template.payload, "id": object_id, "name": f"Bulk {object_id}"}
                session.add(
                    ObjectRow(
                        id=object_id,
                        type_id=template.type_id,
                        type_version=template.type_version,
                        name=payload["name"],
                        version=1,
                        payload=payload,
                        name_source_id=template.name_source_id,
                        property_sources=template.property_sources,
                    )
                )
            await session.flush()
            for link_id, source, target in links:
                payload = {**link.payload, "id": link_id, "source_id": source, "target_id": target}
                session.add(
                    LinkRow(
                        id=link_id,
                        source_id=source,
                        target_id=target,
                        type_id=link.type_id,
                        type_version=link.type_version,
                        version=1,
                        payload=payload,
                        data_source_id=link.data_source_id,
                    )
                )
    finally:
        await database.close()


async def test_more_than_100_requested_nodes_is_rejected(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    bulk = [f"B{i:04}" for i in range(99)]
    await add_rows(settings, bulk, [])
    too_many = await client.post(GRAPH, json={"node_ids": ["S001", *bulk, "X"]})
    assert too_many.status_code == 422
    expanded = await client.post(GRAPH, json={"node_ids": ["S001", *bulk], "expand_id": "S002"})
    assert expanded.status_code == 422
    assert expanded.json()["detail"] == "Graph is limited to 100 objects"
    exact = await client.post(GRAPH, json={"node_ids": ["S001", *bulk]})
    assert exact.status_code == 200
    assert len(exact.json()["objects"]) == 100


async def test_slice_returns_at_most_500_links_and_flags_truncation(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    await add_rows(settings, ["B0001", "B0002"], [])
    await add_rows(settings, [], [(f"L{i:04}", "B0001", "B0002") for i in range(500)])
    full = (await client.post(GRAPH, json={"node_ids": ["B0001", "B0002"]})).json()
    assert len(full["links"]) == 500
    assert full["truncated"] is False
    await add_rows(settings, [], [("L0500", "B0001", "B0002")])
    over = (await client.post(GRAPH, json={"node_ids": ["B0001", "B0002"]})).json()
    assert len(over["links"]) == 500
    assert over["truncated"] is True


async def test_expansion_adds_one_hop_and_flags_overflow(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    await add_rows(settings, ["H0001", "H0002"], [("HL01", "H0001", "H0002")])
    await add_rows(settings, ["H0000"], [("HL00", "H0000", "H0001")])
    one = (await client.post(GRAPH, json={"node_ids": [], "expand_id": "H0000"})).json()
    assert {node["id"] for node in one["objects"]} == {"H0000", "H0001"}
    assert one["truncated"] is False
    fan = [f"F{i:04}" for i in range(120)]
    await add_rows(settings, fan, [(f"FL{i:04}", "H0002", node) for i, node in enumerate(fan)])
    wide = (await client.post(GRAPH, json={"node_ids": [], "expand_id": "H0002"})).json()
    assert len(wide["objects"]) == 100
    assert wide["truncated"] is True


async def test_analysis_bounds_and_flags(client: httpx.AsyncClient, settings: Settings) -> None:
    await seed(client, settings)
    analyze = f"{GRAPH}/analyze"
    for hops in (0, 7):
        bad = await client.post(
            analyze, json={"source_id": "S001", "target_id": "S002", "max_hops": hops}
        )
        assert bad.status_code == 422
    common = [f"C{i:04}" for i in range(101)]
    await add_rows(settings, ["A0001", "A0002", "Z0001", *common], [])
    await add_rows(
        settings,
        [],
        [(f"CA{i:04}", "A0001", node) for i, node in enumerate(common)]
        + [(f"CB{i:04}", "A0002", node) for i, node in enumerate(common)],
    )
    shared = (await client.post(analyze, json={"source_id": "A0001", "target_id": "A0002"})).json()
    assert shared["status"] == "found"
    assert len(shared["common_ids"]) == 100
    assert shared["common_truncated"] is True
    assert shared["graph_complete"] is True
    alone = (await client.post(analyze, json={"source_id": "A0001", "target_id": "Z0001"})).json()
    assert alone["status"] == "no_path"
    await add_rows(settings, [], [(f"M{i:04}", "A0001", "A0002") for i in range(5000)])
    partial = (await client.post(analyze, json={"source_id": "A0001", "target_id": "Z0001"})).json()
    assert partial["graph_complete"] is False
    assert partial["status"] == "limit_reached"
    assert partial["common_truncated"] is True


async def test_object_page_orders_counts_and_bounds(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    await add_rows(settings, ["P0002", "P0001", "P0003"], [])
    page = (await client.get("/api/objects?q=Bulk P&limit=2")).json()
    assert page["total"] == 3
    assert [item["id"] for item in page["items"]] == ["P0001", "P0002"]
    assert (page["offset"], page["limit"]) == (0, 2)
    rest = (await client.get("/api/objects?q=Bulk P&limit=2&offset=2")).json()
    assert [item["id"] for item in rest["items"]] == ["P0003"]
    unknown = (await client.get("/api/objects?kind=nope")).json()
    assert unknown == {"items": [], "total": 0, "offset": 0, "limit": 25}
    assert (await client.get("/api/objects?limit=101")).status_code == 422
    assert (await client.get("/api/objects?offset=-1")).status_code == 422


async def test_degree_counts_links_beyond_the_slice_link_budget(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given two objects joined by 501 links.
    await seed(client, settings)
    await add_rows(settings, ["B0001", "B0002"], [])
    await add_rows(settings, [], [(f"L{i:04}", "B0001", "B0002") for i in range(501)])
    # When both are loaded.
    graph = (await client.post(GRAPH, json={"node_ids": ["B0001", "B0002"]})).json()
    # Then the slice shows 500 links but each degree counts all 501.
    assert len(graph["links"]) == 500
    assert graph["truncated"] is True
    assert graph["degrees"] == {"B0001": 501, "B0002": 501}
