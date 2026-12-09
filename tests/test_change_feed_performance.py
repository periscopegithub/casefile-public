import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from trigger_support import armed, high_value
from type_change_support import BASE, shipping

from harbor.change_reader import load_head
from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import ObjectRecord
from harbor.ontology_writes import Cause, create_objects
from harbor.trigger_engine import evaluate_triggers

pytestmark = pytest.mark.anyio
_ = shipping
SEED_SETS = """
INSERT INTO change_sets (seq, topics, refs, actor, cause_kind, cause_id)
SELECT n, ARRAY['workspace'],
       CASE WHEN n % 10 = 0
            THEN jsonb_build_object('fields', jsonb_build_array('notes'),
                                    'notes', jsonb_build_array('note-' || n))
            ELSE jsonb_build_object('proposals', jsonb_build_array('hidden-' || n)) END,
       'bulk', 'workspace', 'bulk'
FROM generate_series(CAST(:first AS bigint), CAST(:last AS bigint)) AS n
"""


@contextmanager
def counted() -> Iterator[list[str]]:
    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(str(args[2]))

    event.listen(Engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(Engine, "before_cursor_execute", record)


async def seed_sets(settings: Settings, total: int) -> str:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            first = (await load_head(session)).seq + 1
            await session.execute(text(SEED_SETS), {"first": first, "last": first + total - 1})
            await session.execute(
                text("UPDATE change_heads SET seq = :last WHERE id = 1"),
                {"last": first + total - 1},
            )
        async with database.sessions() as session:
            head = await load_head(session)
            return head.cursor(first - 1)
    finally:
        await database.close()


async def page_cost(client: httpx.AsyncClient, cursor: str) -> tuple[int, float]:
    with counted() as statements:
        started = time.perf_counter()
        response = await client.get(f"{BASE}/changes?after={cursor}&limit=50")
        elapsed = time.perf_counter() - started
    assert response.status_code == 200, response.text
    assert len(response.json()["entries"]) == 50
    return len(statements), elapsed


async def test_feed_pages_stay_fast_and_flat(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    assert (await client.get(f"{BASE}/changes")).status_code == 200
    small = await page_cost(client, await seed_sets(settings, 2000))
    large = await page_cost(client, await seed_sets(settings, 18000))
    print(f"feed page: 2k {small[1]:.3f}s/{small[0]} statements, 20k {large[1]:.3f}s/{large[0]}")
    assert abs(small[0] - large[0]) <= 2
    assert large[1] < 0.5


async def bulk(settings: Settings, count: int, batch: str) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await create_objects(
                session,
                [
                    ObjectRecord(
                        id=f"{batch}-{n}",
                        type_id="shipment",
                        name=f"{batch} {n}",
                        properties={"received_crates": 5},
                    )
                    for n in range(count)
                ],
                Cause("importer", "import", batch),
            )
    finally:
        await database.close()


async def evaluation_cost(settings: Settings, count: int, batch: str) -> tuple[int, float]:
    await bulk(settings, count, batch)
    database = Database(settings)
    try:
        with counted() as statements:
            started = time.perf_counter()
            assert await evaluate_triggers(database.sessions) == 0
            elapsed = time.perf_counter() - started
    finally:
        await database.close()
    return len(statements), elapsed


async def test_evaluating_a_large_change_stays_fast_and_flat(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    await armed(client, high_value())
    await evaluation_cost(settings, 10, "warm")
    small = await evaluation_cost(settings, 100, "small")
    large = await evaluation_cost(settings, 1000, "large")
    print(f"evaluator: 100 {small[1]:.3f}s/{small[0]} statements, 1000 {large[1]:.3f}s/{large[0]}")
    assert abs(small[0] - large[0]) <= 3
    assert large[1] <= 2.0
