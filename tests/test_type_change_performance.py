from statistics import median
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from test_write_flatness import separate_workspace

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import (
    EndpointPair,
    LinkType,
    ObjectType,
    OntologySnapshot,
    PropertyDefinition,
)
from harbor.ontology_writes import Cause
from harbor.schemas import Workspace, WorkspaceMeta
from harbor.store import save_workspace_with_ontology

pytestmark = pytest.mark.anyio
BOUND = 2.0
PREVIEW_BOUND = 1.0
OBJECTS_SQL = text(
    """
    INSERT INTO ontology_objects
        (id, type_id, type_version, name, version, payload, name_source_id, property_sources)
    SELECT 'B' || n, 'box', 1, 'Box ' || n, 1, jsonb_build_object(
        'id', 'B' || n, 'type_id', 'box', 'type_version', 1, 'name', 'Box ' || n,
        'description', '', 'properties', jsonb_build_object('count', n % 110), 'version', 1,
        'name_source_id', 'T0001', 'property_sources', jsonb_build_object('count', 'T0001')),
        'T0001', jsonb_build_object('count', 'T0001')
    FROM generate_series(1, :count) AS n
    """
)
LINKS_SQL = text(
    """
    INSERT INTO ontology_links
        (id, source_id, target_id, type_id, type_version, version, payload, data_source_id)
    SELECT 'L' || n, 'B' || (1 + (n - 1) % :objects), 'B' || (1 + n % :objects),
        'next', 1, 1, jsonb_build_object(
        'id', 'L' || n, 'type_id', 'next', 'type_version', 1,
        'source_id', 'B' || (1 + (n - 1) % :objects), 'target_id', 'B' || (1 + n % :objects),
        'evidence_ids', jsonb_build_array('E1'), 'metadata', '{}'::jsonb, 'version', 1,
        'data_source_id', 'T0001'), 'T0001'
    FROM generate_series(1, :count) AS n
    """
)
BOX = ObjectType(
    id="box",
    label="Box",
    properties=[PropertyDefinition(name="count", label="Count", kind="integer", nullable=True)],
)
NEXT = LinkType(
    id="next",
    label="Next",
    directional=True,
    allowed_pairs=[EndpointPair(source="box", target="box")],
)


async def seed(settings: Settings, objects: int) -> None:
    from hashlib import sha256

    from harbor.schemas import Evidence

    content = "Synthetic boxes."
    workspace = Workspace(
        meta=WorkspaceMeta(title="Performance", description="Synthetic bulk workspace"),
        hypotheses=[],
        evidence=[
            Evidence(
                id="E1",
                title="Boxes",
                kind="text",
                content=content,
                occurred_at="2024-01-01",
                sha256=sha256(content.encode()).hexdigest(),
            )
        ],
        ontology=OntologySnapshot(
            object_types=[BOX], link_types=[NEXT], objects=[], links=[], assertions=[]
        ),
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await save_workspace_with_ontology(session, workspace, Cause("test", "setup", "perf"))
            await session.execute(OBJECTS_SQL, {"count": objects})
            await session.execute(LINKS_SQL, {"count": objects * 2, "objects": objects})
            await session.execute(text("ANALYZE"))
    finally:
        await database.close()


class Statements:
    def __init__(self) -> None:
        self.count = 0

    def __call__(self, *_args: Any) -> None:
        self.count += 1


async def propose(client: httpx.AsyncClient, change: dict[str, Any]) -> str:
    api = "/api"
    version = (await client.get(f"{api}/workspace")).json()["meta"]["version"]
    response = await client.post(
        f"{api}/proposals",
        json={
            "title": "Change",
            "action": "change_type",
            "idempotency_key": str(uuid4()),
            "expected_version": version,
            "evidence_ids": [],
            "type_change": change,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


async def timed_review(client: httpx.AsyncClient, proposal_id: str) -> tuple[float, int]:
    counter = Statements()
    event.listen(Engine, "before_cursor_execute", counter)
    try:
        started = perf_counter()
        response = await client.post(
            f"/api/proposals/{proposal_id}/review",
            json={"decision": "approved"},
            headers=org_fixture.APPROVER_HEADERS,
        )
        elapsed = perf_counter() - started
    finally:
        event.remove(Engine, "before_cursor_execute", counter)
    assert response.status_code == 200, response.text
    return elapsed, counter.count


async def constrain(client: httpx.AsyncClient) -> dict[str, tuple[float, int]]:
    limit = await propose(
        client,
        {
            "subject": "value_type",
            "type_kind": "value",
            "type_id": "box_count",
            "base_version": 0,
            "reason": "Boxes hold 0-100",
            "definition": {
                "id": "box_count",
                "version": 1,
                "label": "Box count",
                "base": "integer",
                "minimum": 0,
                "maximum": 100,
            },
        },
    )
    await timed_review(client, limit)
    ranged = BOX.model_dump(mode="json")
    ranged["version"] = 2
    ranged["properties"][0]["value_type"] = {"id": "box_count", "version": 1}
    objects = await propose(
        client,
        {
            "subject": "object_type",
            "type_kind": "object",
            "type_id": "box",
            "base_version": 1,
            "definition": ranged,
            "reason": "Limit boxes",
        },
    )
    tightened = {**NEXT.model_dump(mode="json"), "version": 2, "cardinality": "many_to_one"}
    links = await propose(
        client,
        {
            "subject": "link_type",
            "type_kind": "link",
            "type_id": "next",
            "base_version": 1,
            "definition": tightened,
            "reason": "One next box",
        },
    )
    return {
        "objects": await timed_review(client, objects),
        "links": await timed_review(client, links),
    }


async def violations(settings: Settings) -> dict[str, int]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            rows = await session.execute(
                text("SELECT rule, count(*) FROM ontology_violations GROUP BY 1")
            )
            return {rule: count for rule, count in rows.tuples()}
    finally:
        await database.close()


async def test_constraining_approvals_stay_fast_and_flat(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given this workspace with 1,000 boxes and a separate one with 10,000
    await seed(settings, 1_000)
    await org_fixture.approver(settings)
    async with separate_workspace(settings) as (bulk, bulk_client):
        await seed(bulk, 10_000)
        await org_fixture.approver(bulk)

        # When each approves the same constraining type changes
        small = await constrain(client)
        large = await constrain(bulk_client)
        flagged = await violations(bulk)

    # Then the large approvals stay fast, cost the same statements and flag the expected records
    print(
        f"\n1k:  objects {small['objects'][0]:.3f}s/{small['objects'][1]} statements, "
        f"links {small['links'][0]:.3f}s/{small['links'][1]} statements"
    )
    print(
        f"10k: objects {large['objects'][0]:.3f}s/{large['objects'][1]} statements, "
        f"links {large['links'][0]:.3f}s/{large['links'][1]} statements"
    )
    assert large["objects"][0] < BOUND and large["links"][0] < BOUND
    for kind in ("objects", "links"):
        assert abs(large[kind][1] - small[kind][1]) <= 2, (kind, small[kind][1], large[kind][1])
    assert flagged["range"] == sum(1 for n in range(1, 10_001) if n % 110 > 100)
    assert flagged["cardinality"] == 20_000


async def test_preview_over_ten_thousand_records(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(settings, 10_000)
    await org_fixture.approver(settings)
    api = "/api"
    limit = await propose(
        client,
        {
            "subject": "value_type",
            "type_kind": "value",
            "type_id": "box_count",
            "base_version": 0,
            "reason": "Boxes hold 0-100",
            "definition": {
                "id": "box_count",
                "version": 1,
                "label": "Box count",
                "base": "integer",
                "minimum": 0,
                "maximum": 100,
            },
        },
    )
    await timed_review(client, limit)
    ranged = BOX.model_dump(mode="json")
    ranged["version"] = 2
    ranged["properties"][0]["value_type"] = {"id": "box_count", "version": 1}
    body = {
        "subject": "object_type",
        "type_kind": "object",
        "type_id": "box",
        "base_version": 1,
        "definition": ranged,
        "reason": "Limit boxes",
    }
    timings = []
    for _ in range(5):
        started = perf_counter()
        response = await client.post(f"{api}/types/preview", json=body)
        timings.append(perf_counter() - started)
        assert response.status_code == 200, response.text
    print(f"\npreview median {median(timings):.3f}s over {timings}")
    assert response.json()["records_to_migrate"] == 10_000
    assert median(timings) < PREVIEW_BOUND
