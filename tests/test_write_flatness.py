import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from hashlib import sha256
from time import perf_counter
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import (
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyAssertion,
    PropertyDefinition,
    SourceReference,
)
from harbor.ontology_writes import Cause
from harbor.schemas import Evidence, Workspace, WorkspaceMeta
from harbor.store import save_workspace_with_ontology

pytestmark = pytest.mark.anyio
SIZES = {"flat-small": 50, "flat-large": 2000}


@asynccontextmanager
async def separate_workspace(
    settings: Settings,
) -> AsyncIterator[tuple[Settings, httpx.AsyncClient]]:
    from harbor.cli import initialize
    from harbor.main import create_app

    config = settings.model_copy(update={"database_schema": "test_ontograph_" + uuid4().hex})
    admin = Database(settings)
    try:
        async with admin.engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{config.database_schema}"'))
        try:
            await initialize(config)
            app = create_app(config)
            token = config.development_token.get_secret_value()
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                    headers={"Authorization": f"Bearer {token}"},
                ) as client:
                    yield config, client
        finally:
            async with admin.engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{config.database_schema}" CASCADE'))
    finally:
        await admin.close()


def generated_workspace(size: int) -> Workspace:
    content = "country: GB"
    evidence = Evidence(
        id="E1",
        title="Registry extract",
        kind="text",
        content=content,
        occurred_at="2026-10-15",
        sha256=sha256(content.encode()).hexdigest(),
    )
    source = SourceReference(
        evidence_id="E1", version=1, sha256=evidence.sha256, locator=evidence.locator, quote=content
    )
    person = ObjectType(
        id="person",
        label="Person",
        properties=[PropertyDefinition(name="country", label="Country", kind="text")],
    )
    objects = [
        ObjectRecord(id=f"P{i:05}", name=f"Person {i}", type_id="person", properties={})
        for i in range(size)
    ]
    assertions = [
        PropertyAssertion(
            id=f"P{i:05}:country",
            object_id=f"P{i:05}",
            property_name="country",
            value="GB",
            source=source,
        )
        for i in range(size)
    ]
    return Workspace(
        meta=WorkspaceMeta(title=f"Flatness {size}", description="Generated flatness workspace"),
        evidence=[evidence],
        hypotheses=[],
        ontology=OntologySnapshot(
            object_types=[person], link_types=[], objects=objects, assertions=assertions, links=[]
        ),
    )


@contextmanager
def counted() -> Iterator[list[str]]:
    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(args[2])

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(Engine, "before_cursor_execute", record)


approval_statements: dict[str, list[str]] = {}
note_statements: dict[str, list[str]] = {}
ONTOLOGY = "ontology_"


async def seed(settings: Settings, size: int) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await save_workspace_with_ontology(
                session, generated_workspace(size), Cause("test", "setup", "flatness")
            )
    finally:
        await database.close()


async def approval_cost(client: httpx.AsyncClient, name: str) -> tuple[int, float]:
    root = "/api"
    target = "P00007"
    proposal = await client.post(
        f"{root}/proposals",
        json={
            "action": "select_property_value",
            "title": "Display the registry country",
            "target_id": target,
            "expected_version": 1,
            "evidence_ids": ["E1"],
            "idempotency_key": str(uuid4()),
            "property_selection": {
                "assertion_id": f"{target}:country",
                "expected_object_version": 1,
                "reason": "Registry extract is authoritative",
            },
        },
    )
    assert proposal.status_code == 200, proposal.text
    with counted() as statements:
        started = perf_counter()
        review = await client.post(
            f"{root}/proposals/{proposal.json()['id']}/review",
            json={"decision": "approved"},
            headers=org_fixture.APPROVER_HEADERS,
        )
        elapsed = perf_counter() - started
    assert review.status_code == 200, review.text
    approval_statements[name] = statements
    return len(statements), elapsed


async def note_cost(client: httpx.AsyncClient, name: str) -> int:
    with counted() as statements:
        response = await client.post("/api/notes", json={"body": "Checked"})
    assert response.status_code == 200, response.text
    note_statements[name] = statements
    return len(statements)


async def test_one_approval_costs_the_same_at_50_and_2000_objects(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given this workspace with 50 objects and a separate one with 2000
    await seed(settings, SIZES["flat-small"])
    await org_fixture.approver(settings)
    async with separate_workspace(settings) as (large, large_client):
        await seed(large, SIZES["flat-large"])
        await org_fixture.approver(large)
        clients = {"flat-small": client, "flat-large": large_client}

        # When each approves the same property selection and adds the same note
        costs = {name: await approval_cost(clients[name], name) for name in SIZES}
        notes = {name: await note_cost(clients[name], name) for name in SIZES}

    # Then both cost the same statements, and only id lookups touch the records
    for name, (statements, seconds) in costs.items():
        print(
            f"{name}: {SIZES[name]} objects, approval {statements} statements, "
            f"{seconds * 1000:.1f} ms; note {notes[name]} statements"
        )
    assert costs["flat-small"][0] == costs["flat-large"][0]
    assert notes["flat-small"] == notes["flat-large"]
    assert not any(ONTOLOGY in s for s in note_statements["flat-large"])
    for statement in approval_statements["flat-large"]:
        if "FROM ontology_objects" in statement or "FROM ontology_assertions" in statement:
            assert re.search(r"\.(id|object_id) (IN|=)", statement), statement
