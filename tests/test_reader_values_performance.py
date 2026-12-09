"""D19: an entities page sorted by a property stays within 6 statements and 500 ms.

Run alone (exclusive lock): the time bound means nothing on a busy machine.
"""

import time
from datetime import date
from typing import Final

import org_fixture
import pytest
from sqlalchemy import text
from test_change_feed_performance import counted

from harbor.config import Settings
from harbor.database import Database
from harbor.entities import query_entities
from harbor.entity_contracts import EntityQuery
from harbor.ontograph_seed_schema import object_types
from harbor.ontology_contracts import ObjectRecord, OntologySnapshot, PropertyAssertion
from harbor.ontology_writes import Cause, create_objects, replace_types
from harbor.source_policy import SourcePolicy

pytestmark = pytest.mark.anyio
PEOPLE: Final = 2000
SOURCES: Final = 12
READABLE: Final = 10
NATIONS: Final = (
    "Albanian",
    "Brazilian",
    "Chilean",
    "Danish",
    "Egyptian",
    "Fijian",
    "Ghanaian",
)
OLDER: Final = date(2024, 1, 1)
NEWER: Final = date(2025, 1, 1)


def source(n: int) -> str:
    return f"seed-perf-{n:02}"


def person(i: int) -> tuple[ObjectRecord, list[PropertyAssertion]]:
    own, other = source(i % SOURCES + 1), source((i + 5) % SOURCES + 1)
    pid = f"P{i:04}"
    gender = "F" if i % 2 else "M"
    newer = NATIONS[(i + 3) % len(NATIONS)]
    values = [
        ("name", f"Person {i:04}", own, None),
        ("nationality", NATIONS[i % len(NATIONS)], own, OLDER),
        ("nationality", newer, other, NEWER),
        ("gender", gender, own, None),
    ]
    candidates = [
        PropertyAssertion(
            id=f"{pid}-{key}-{origin}",
            object_id=pid,
            property_name=key,
            value=value,
            data_source_id=origin,
            source_date=dated,
        )
        for key, value, origin, dated in values
    ]
    record = ObjectRecord(
        id=pid,
        type_id="person",
        name=f"Person {i:04}",
        name_source_id=own,
        properties={"nationality": newer, "gender": gender},
        property_sources={"nationality": other, "gender": own},
    )
    return record, candidates


async def plant_people(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for n in range(1, SOURCES + 1):
                registered = await org_fixture.register_source(session, f"Perf {n:02}", readers=())
                if registered != source(n):
                    raise AssertionError(f"Perf {n:02} registered as {registered}")
            definition = object_types()[0]
            assert definition.id == "person"
            await replace_types(
                session,
                OntologySnapshot(
                    object_types=[definition], link_types=[], objects=[], assertions=[], links=[]
                ),
            )
            people = [person(i) for i in range(PEOPLE)]
            await create_objects(
                session,
                [record for record, _ in people],
                Cause("test", "test", "task-18-performance", source(1)),
                candidates=[c for _, values in people for c in values],
            )
        async with database.engine.connect() as connection:
            await connection.execute(text("ANALYZE ontology_objects, ontology_assertions"))
    finally:
        await database.close()


async def test_an_entities_page_sorted_by_a_property_runs_six_statements_within_500_ms(
    settings: Settings,
) -> None:
    # Given 2,000 people, each with values from several of 12 sources
    await plant_people(settings)
    policy = SourcePolicy(frozenset(source(n) for n in range(1, READABLE + 1)))
    request = EntityQuery(type_id="person", sort="nationality", order="asc", page=1, per_page=25)
    named = sum(1 for i in range(PEOPLE) if i % SOURCES < READABLE)

    database = Database(settings)
    try:
        async with database.sessions() as session:
            # When a reader of ten sources reads a page sorted by nationality, after a warm-up
            await query_entities(session, policy, request)
            with counted() as statements:
                started = time.perf_counter()
                page = await query_entities(session, policy, request)
                elapsed = time.perf_counter() - started
    finally:
        await database.close()

    # Then the page is full, counts only people she can name, and stays within the budget
    print(f"entities page: {len(statements)} statements, {elapsed * 1000:.1f} ms")
    assert len(page.items) == 25
    assert page.total == named == 1668
    assert len(statements) <= 6, statements
    assert elapsed <= 0.5
