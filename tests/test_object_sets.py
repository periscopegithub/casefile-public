from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

import pytest
from object_set_seed import LINKS, OBJECTS, seed_sets
from pydantic import TypeAdapter
from sqlalchemy import func, select, text
from visibility_stubs import DenyAll

from harbor import object_sets
from harbor.config import Settings
from harbor.database import Database
from harbor.object_set_contracts import ObjectQuery, ObjectSet
from harbor.ontology_rows import ObjectRow
from harbor.ontology_writes import ROOT_SOURCE
from harbor.source_policy import ALLOW_ALL

pytestmark = pytest.mark.anyio
SETS: TypeAdapter[Any] = TypeAdapter(ObjectSet)
BY_ID = {o.id: o for o in OBJECTS}


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    database = Database(settings)
    await seed_sets(database)
    try:
        yield database
    finally:
        await database.close()


def oracle_filter(obj: Any, item: dict[str, Any]) -> bool:
    props = obj.properties
    name, op = item["property"], item["op"]
    if op == "missing":
        return props.get(name) is None
    if name not in props or props[name] is None:
        return False
    value = props[name]
    if op == "equals":
        return value == item["value"]
    if op == "in":
        return value in item["values"]
    if isinstance(value, str) and "T" in value and ":" in value:
        value = datetime.fromisoformat(value)
        low = datetime.fromisoformat(item["gte"]) if "gte" in item else None
        high = datetime.fromisoformat(item["lte"]) if "lte" in item else None
    else:
        low, high = item.get("gte"), item.get("lte")
    return (low is None or value >= low) and (high is None or value <= high)


def neighbours(ids: set[str], link_type: str | None, direction: str) -> set[str]:
    found: set[str] = set()
    for link in LINKS:
        if link_type and link.type_id != link_type:
            continue
        if direction in ("out", "either") and link.source_id in ids:
            found.add(link.target_id)
        if direction in ("in", "either") and link.target_id in ids:
            found.add(link.source_id)
    return found


def oracle(raw: dict[str, Any]) -> set[str]:
    match raw["kind"]:
        case "base":
            result = set()
            for obj in OBJECTS:
                if raw.get("types") and obj.type_id not in raw["types"]:
                    continue
                if raw.get("q") and raw["q"].strip().lower() not in obj.name.lower():
                    continue
                if not all(oracle_filter(obj, f) for f in raw.get("filters", [])):
                    continue
                if not all(
                    obj.id
                    in neighbours(
                        {link["object_id"]},
                        link["link_type"],
                        flip(link.get("direction", "either")),
                    )
                    for link in raw.get("linked_to", [])
                ):
                    continue
                result.add(obj.id)
            return result
        case "around":
            found = neighbours(
                oracle(raw["of"]), raw.get("link_type"), raw.get("direction", "either")
            )
            return {i for i in found if not raw.get("types") or BY_ID[i].type_id in raw["types"]}
        case "union":
            return set().union(*(oracle(s) for s in raw["sets"]))
        case "intersect":
            return set.intersection(*(oracle(s) for s in raw["sets"]))
        case _:
            first, *rest = (oracle(s) for s in raw["sets"])
            return first - set().union(*rest)


def flip(direction: str) -> str:
    return {"out": "in", "in": "out", "either": "either"}[direction]


def base(**fields: Any) -> dict[str, Any]:
    return {"kind": "base", **fields}


def f(name: str, op: str, **operands: Any) -> dict[str, Any]:
    return {"property": name, "op": op, **operands}


CASES = [
    base(),
    base(types=["person"]),
    base(q="north"),
    base(q="  NORTH  "),
    base(q="100%_"),
    base(types=["person"], filters=[f("age", "equals", value=30)]),
    base(types=["person"], filters=[f("age", "in", values=[20, 22, 99])]),
    base(types=["person"], filters=[f("age", "range", gte=30, lte=50)]),
    base(types=["person"], filters=[f("score", "range", gte=4, lte=12.5)]),
    base(types=["person"], filters=[f("score", "equals", value=4)]),
    base(types=["person"], filters=[f("joined", "range", gte="2015-01-01")]),
    base(types=["person"], filters=[f("joined", "range", lte="2012-06-30")]),
    base(types=["person"], filters=[f("seen", "range", gte="2024-03-10T00:00:00+00:00")]),
    base(types=["person"], filters=[f("seen", "range", lte="2024-03-05T12:00:00+05:00")]),
    base(types=["person"], filters=[f("active", "equals", value=True)]),
    base(types=["person"], filters=[f("active", "missing")]),
    base(types=["person"], filters=[f("country", "missing")]),
    base(types=["person"], filters=[f("country", "equals", value="GB")]),
    base(filters=[f("country", "in", values=["GB", "HK"])]),
    base(types=["person"], filters=[f("nickname", "range", gte="nick10", lte="nick19")]),
    base(types=["person"], filters=[f("extra", "missing")]),
    base(types=["vessel"], filters=[f("tonnage", "range", gte=1000, lte=3000)]),
    base(types=["person"], filters=[f("age", "range", gte=20), f("country", "equals", value="US")]),
    base(linked_to=[{"link_type": "employed", "object_id": "O2"}]),
    base(linked_to=[{"link_type": "employed", "object_id": "O2", "direction": "out"}]),
    base(linked_to=[{"link_type": "knows", "object_id": "P05", "direction": "in"}]),
    base(linked_to=[{"link_type": "knows", "object_id": "P05"}]),
    {
        "kind": "around",
        "of": base(types=["organization"], q="north"),
        "link_type": "employed",
        "direction": "in",
    },
    {
        "kind": "around",
        "of": base(types=["person"], filters=[f("age", "range", lte=24)]),
        "direction": "out",
    },
    {"kind": "around", "of": base(q="Vessel 3")},
    {
        "kind": "around",
        "of": {"kind": "around", "of": {"kind": "around", "of": base(q="Vessel 1")}},
        "types": ["person"],
    },
    {"kind": "union", "sets": [base(types=["vessel"]), base(q="north")]},
    {
        "kind": "intersect",
        "sets": [
            base(types=["person"], filters=[f("age", "range", gte=30)]),
            {"kind": "around", "of": base(q="north"), "link_type": "employed"},
        ],
    },
    {
        "kind": "subtract",
        "sets": [base(types=["person"]), base(filters=[f("country", "missing")]), base(q="Same")],
    },
]


async def run(database: Database, raw: dict[str, Any], **query: Any) -> Any:
    async with database.sessions.begin() as session:
        return await object_sets.query(
            session, ALLOW_ALL, ObjectQuery.model_validate({"set": raw, **query})
        )


@pytest.mark.parametrize("raw", CASES)
async def test_sets_match_the_reference_evaluation(database: Database, raw: dict[str, Any]) -> None:
    expected = oracle(raw)
    page = await run(database, raw, limit=100)
    assert {item.id for item in page.items} == expected
    assert page.total == len(expected)
    ordered = sorted(expected, key=lambda i: (BY_ID[i].name, i))
    assert [item.id for item in page.items] == ordered
    assert page.next_cursor is None


async def test_counts_ignore_the_top_level_type_picker(database: Database) -> None:
    raw = base(types=["person"], q="o")
    page = await run(database, raw)
    everything = oracle(base(q="o"))
    expected = {}
    for i in everything:
        expected[BY_ID[i].type_id] = expected.get(BY_ID[i].type_id, 0) + 1
    assert page.counts == expected
    assert page.total == len(oracle(raw))


async def test_keyset_paging_visits_every_object_once(database: Database) -> None:
    raw = base()
    seen: list[str] = []
    cursor = None
    while True:
        page = await run(database, raw, limit=7, cursor=cursor)
        assert len(page.items) <= 7
        seen.extend(item.id for item in page.items)
        cursor = page.next_cursor
        if cursor is None:
            break
    assert seen == sorted(BY_ID, key=lambda i: (BY_ID[i].name, i))
    first = seen.index("P01")
    assert seen[first : first + 3] == ["P01", "P02", "P03"]


@pytest.mark.parametrize("cursor", ["abc", "eyJuIjoxfQ", "e30"])
async def test_tampered_cursors_are_refused(database: Database, cursor: str) -> None:
    with pytest.raises(object_sets.InvalidCursor):
        await run(database, base(), cursor=cursor)


async def test_a_cursor_only_fits_its_own_set(database: Database) -> None:
    page = await run(database, base(), limit=2)
    assert page.next_cursor is not None
    with pytest.raises(object_sets.InvalidCursor):
        await run(database, base(types=["person"]), limit=2, cursor=page.next_cursor)


async def test_hostile_values_are_bound_not_executed(database: Database) -> None:
    for raw in [
        base(types=["person"], filters=[f("country", "equals", value="' OR 1=1 --")]),
        base(types=["person"], filters=[f("nickname", "range", gte="'; DROP TABLE x;--")]),
        base(q="%' OR '1'='1"),
    ]:
        page = await run(database, raw)
        assert page.total == len(oracle(raw))
    async with database.sessions() as session:
        assert await session.scalar(select(func.count()).select_from(ObjectRow)) == len(OBJECTS)


async def test_definition_errors_are_raised_before_querying(database: Database) -> None:
    with pytest.raises(object_sets.DefinitionError) as error:
        await run(database, base(filters=[f("height", "missing")]))
    assert error.value.path == "set.filters.0.property"


async def test_deny_all_visibility_empties_results_counts_and_hops(database: Database) -> None:
    for raw in [
        base(),
        {"kind": "around", "of": base(q="north")},
        base(linked_to=[{"link_type": "employed", "object_id": "O2"}]),
    ]:
        async with database.sessions.begin() as session:
            page = await object_sets.query(
                session, DenyAll(), ObjectQuery.model_validate({"set": raw})
            )
        assert (page.items, page.total, page.counts, page.next_cursor) == ([], 0, {}, None)


async def test_offset_paging_for_the_compatibility_route(database: Database) -> None:
    async with database.sessions.begin() as session:
        page = await object_sets.query(
            session,
            ALLOW_ALL,
            ObjectQuery.model_validate({"set": base(), "limit": 5}),
            offset=5,
        )
    ordered = sorted(BY_ID, key=lambda i: (BY_ID[i].name, i))
    assert [item.id for item in page.items] == ordered[5:10]


async def test_slow_queries_time_out(database: Database, monkeypatch: pytest.MonkeyPatch) -> None:
    compile_set = object_sets.compile_set

    def slow(*args: Any, **kwargs: Any) -> Any:
        return compile_set(*args, **kwargs).where(text("(SELECT true FROM pg_sleep(0.2))"))

    monkeypatch.setattr(object_sets, "compile_set", slow)
    monkeypatch.setattr(object_sets, "STATEMENT_TIMEOUT", "20ms")
    with pytest.raises(object_sets.ObjectQueryTimeout):
        await run(database, base())


async def test_get_object_respects_visibility(database: Database) -> None:
    async with database.sessions() as session:
        found = await object_sets.get_object(session, ALLOW_ALL, "P01")
        hidden = await object_sets.get_object(session, DenyAll(), "P01")
        missing = await object_sets.get_object(session, ALLOW_ALL, "nope")
    assert found is not None and found.name == "Same Name"
    assert hidden is None and missing is None


def test_every_case_parses() -> None:
    for raw in CASES:
        SETS.validate_python(raw)


async def add_objects(database: Database, *records: dict[str, Any]) -> None:
    async with database.sessions.begin() as session:
        for record in records:
            sources = dict.fromkeys(record["properties"], ROOT_SOURCE)
            session.add(
                ObjectRow(
                    id=record["id"],
                    type_id=record["type_id"],
                    type_version=1,
                    name=record["name"],
                    version=1,
                    payload={
                        "type_version": 1,
                        "version": 1,
                        "description": "",
                        **record,
                        "name_source_id": ROOT_SOURCE,
                        "property_sources": sources,
                    },
                    name_source_id=ROOT_SOURCE,
                    property_sources=sources,
                )
            )


async def test_cursors_survive_long_and_non_ascii_names(database: Database) -> None:
    await add_objects(
        database,
        {"id": "L1", "type_id": "vessel", "name": "Z" + "长" * 499, "properties": {}},
        {"id": "L2", "type_id": "vessel", "name": "Z" + "x" * 499, "properties": {}},
        {"id": "L3", "type_id": "vessel", "name": "Zz", "properties": {}},
    )
    seen: list[str] = []
    cursor = None
    while True:
        page = await run(database, base(types=["vessel"]), limit=1, cursor=cursor)
        seen.extend(item.id for item in page.items)
        cursor = page.next_cursor
        if cursor is None:
            break
    assert sorted(seen) == ["L1", "L2", "L3", "V1", "V2", "V3", "V4", "V5"]
    assert len(seen) == len(set(seen))


async def test_counts_skip_types_whose_property_kind_differs(database: Database) -> None:
    raw = base(types=["organization"], filters=[f("code", "range", gte=20)])
    page = await run(database, raw)
    assert {item.id for item in page.items} == {"O2", "O3", "O4", "O5"}
    assert page.counts == {"organization": 4}
    missing = await run(database, base(types=["person"], filters=[f("age", "missing")]))
    assert missing.counts == {}


async def test_timestamps_python_accepts_but_postgres_rejects_do_not_crash(
    database: Database,
) -> None:
    await add_objects(
        database,
        {
            "id": "W1",
            "type_id": "person",
            "name": "Week form",
            "properties": {"seen": "2024-W01-1T00:00:00+00:00"},
        },
        {
            "id": "W2",
            "type_id": "person",
            "name": "Basic form",
            "properties": {"seen": "20240101T000000+0000"},
        },
        {
            "id": "W3",
            "type_id": "person",
            "name": "Far offset",
            "properties": {"seen": "2024-06-01T00:00:00+20:00"},
        },
    )
    raw = base(types=["person"], filters=[f("seen", "range", gte="2024-03-10T00:00:00+00:00")])
    page = await run(database, raw, limit=100)
    assert page.total == len(oracle(raw))
    assert not {"W1", "W2", "W3"} & {item.id for item in page.items}
