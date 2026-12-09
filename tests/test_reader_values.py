import json
from collections.abc import Callable
from datetime import date
from typing import Any, Final

import httpx
import org_fixture
import pytest
from qa_graph import load_qa_graph
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import source_policy
from harbor.analytical_contracts import AnalyticalToolCall
from harbor.analytical_tools import inspect_object
from harbor.assistant.tool_plugins.query_objects.tool import query_objects
from harbor.auth import Identity, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_records import IngestionSession
from harbor.ids import stable_id
from harbor.ontology_contracts import (
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyAssertion,
    PropertyDefinition,
)
from harbor.ontology_rows import ObjectRow
from harbor.ontology_writes import ROOT_SOURCE, Cause, add_assertions, pin_value
from harbor.source_policy import ALLOW_ALL, SourcePolicy, reader_name_sql, reader_sort_sql
from harbor.store import load_workspace, save_workspace_with_ontology

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
READERS: Final = ("ana", "cara")
CAUSE: Final = Cause("test", "test", "reader-values")
ROOT_READER: Final = SourcePolicy(frozenset({ROOT_SOURCE}))
VESSEL: Final = ObjectType(
    id="vessel",
    label="Vessel",
    properties=[PropertyDefinition(name="flag", label="Flag", kind="text", nullable=True)],
)
VESSELS: Final = (
    ObjectRecord(id="V1", type_id="vessel", name="Alba", properties={"flag": "Panama"}),
    ObjectRecord(id="V2", type_id="vessel", name="Brio", properties={"flag": None}),
    ObjectRecord(id="V3", type_id="vessel", name="Coral", properties={}),
)


@pytest.fixture
async def qa_fixture(settings: Settings, org: org_fixture.Org) -> None:
    await load_qa_graph(settings)


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def value_id(object_id: str, key: str, value: object, source: str) -> str:
    return stable_id("value", object_id, key, canonical(value), source)


def json_object(value: object) -> dict[str, Any]:
    assert isinstance(value, dict), value
    return value


async def detail(client: httpx.AsyncClient, object_id: str) -> dict[str, Any]:
    response = await client.get(f"/api/objects/{object_id}")
    assert response.status_code == 200, response.text
    return response.json()


async def nationalities(clients: Clients) -> dict[str, tuple[Any, dict[str, str]]]:
    seen = {reader: (await detail(clients(reader), "P1"))["object"] for reader in READERS}
    return {
        reader: (record["properties"].get("nationality"), record.get("pinned", {}))
        for reader, record in seen.items()
    }


async def object_version(session: AsyncSession, object_id: str) -> int:
    version = await session.scalar(select(ObjectRow.version).where(ObjectRow.id == object_id))
    assert version is not None
    return version


async def test_anas_nationality_is_the_latest_readable_candidate_when_the_primary_is_ica(
    client_as: Clients, qa_fixture: None
) -> None:
    # Given P1, whose stored primary nationality is ICA's Indonesian (dated 2026-03-01), with an
    # undated SPF candidate Singaporean
    # When ana and cara read P1
    ana = await detail(client_as("ana"), "P1")
    cara = await detail(client_as("cara"), "P1")

    # Then ana sees SPF's value, labelled, and no ICA candidate
    assert ana["object"]["properties"]["nationality"] == "Singaporean"
    assert ana["object"]["property_sources"]["nationality"] == "seed-spf"
    assert ana["source_labels"] == {"seed-spf": "SPF", "seed-cnb-surveillance": "CNB Surveillance"}
    assert all(item["data_source_id"] != "seed-ica" for item in ana["assertions"])

    # And cara sees the ICA primary, labelled ICA, and both nationality candidates
    assert cara["object"]["properties"]["nationality"] == "Indonesian"
    assert cara["object"]["property_sources"]["nationality"] == "seed-ica"
    assert cara["source_labels"] == {
        "seed-spf": "SPF",
        "seed-ica": "ICA",
        "seed-cnb-surveillance": "CNB Surveillance",
    }
    assert sorted(
        (item["value"], item["data_source_id"])
        for item in cara["assertions"]
        if item["property_name"] == "nationality"
    ) == [("Indonesian", "seed-ica"), ("Singaporean", "seed-spf")]


async def test_sorting_by_nationality_orders_readable_values_with_missing_last(
    settings: Settings, qa_fixture: None
) -> None:
    database = Database(settings)
    orders: dict[str, list[str]] = {}
    try:
        async with database.sessions() as session:
            for reader in READERS:
                # Given the reader's visibility of the people P1, P2 and P3
                visibility = await source_policy.visibility_for(session, Identity(id=reader))
                readable = visibility.readable
                value = reader_sort_sql(
                    ObjectRow, "nationality", readable, declared={"nationality"}
                )

                # When the visible people are sorted by the nationality the reader reads
                statement = visibility.objects(
                    select(ObjectRow.id).where(ObjectRow.type_id == "person")
                ).order_by(
                    value.asc().nulls_last(), reader_name_sql(ObjectRow, readable), ObjectRow.id
                )
                orders[reader] = list(await session.scalars(statement))
    finally:
        await database.close()

    # Then ana's order uses SPF's Singaporean for P1 and puts P3, whose only value is ICA's,
    # last; cara's uses the ICA values
    assert orders == {"ana": ["P2", "P1", "P3"], "cara": ["P1", "P2", "P3"]}


async def test_an_explicit_null_sorts_with_the_missing_values_in_either_direction(
    settings: Settings,
) -> None:
    database = Database(settings)
    orders: dict[tuple[str, str], list[str]] = {}
    try:
        # Given vessels flagged Panama, flagged with an explicit null and not flagged at all
        async with database.sessions.begin() as session:
            current = await load_workspace(session, locked=True, ontology=False)
            snapshot = OntologySnapshot(
                object_types=[VESSEL], link_types=[], objects=list(VESSELS), assertions=[], links=[]
            )
            await save_workspace_with_ontology(
                session, current.model_copy(update={"ontology": snapshot}), CAUSE
            )

        # When a reader of every value and a policy that reads their source sort them by flag,
        # first ascending, then descending
        async with database.sessions() as session:
            for name, visibility in (("every value", ALLOW_ALL), ("policy", ROOT_READER)):
                readable = visibility.readable
                flag = reader_sort_sql(ObjectRow, "flag", readable, declared={"flag"})
                for direction, ordered in (("asc", flag.asc()), ("desc", flag.desc())):
                    statement = visibility.objects(
                        select(ObjectRow.id).where(ObjectRow.type_id == "vessel")
                    ).order_by(ordered.nulls_last(), reader_name_sql(ObjectRow, readable))
                    orders[(name, direction)] = list(await session.scalars(statement))
    finally:
        await database.close()

    # Then the explicit null sorts with the missing flag, after Panama, either way
    assert orders == dict.fromkeys(orders, ["V1", "V2", "V3"])


async def test_a_pin_wins_only_for_readers_who_can_read_it(
    settings: Settings, client_as: Clients, qa_fixture: None
) -> None:
    spf = value_id("P1", "nationality", "Singaporean", "seed-spf")
    database = Database(settings)
    try:
        # Given P1's SPF value, pinned over the newer ICA primary
        async with database.sessions.begin() as session:
            await pin_value(session, "P1", spf, await object_version(session, "P1"), CAUSE)
        pinned_spf = await nationalities(client_as)

        # When a newer ICA value is added and pinned instead
        newer = PropertyAssertion(
            id="P1-nationality-ica-april",
            object_id="P1",
            property_name="nationality",
            value="Indonesian",
            data_source_id="seed-ica",
            source_date=date(2026, 4, 1),
        )
        async with database.sessions.begin() as session:
            await add_assertions(session, [newer], CAUSE)
        async with database.sessions.begin() as session:
            await pin_value(session, "P1", newer.id, await object_version(session, "P1"), CAUSE)
        pinned_ica = await nationalities(client_as)
    finally:
        await database.close()

    # Then the SPF pin is everyone's value
    assert pinned_spf == {
        "ana": ("Singaporean", {"nationality": spf}),
        "cara": ("Singaporean", {"nationality": spf}),
    }

    # And the ICA pin is cara's, while ana, who cannot read it, still sees SPF's value
    assert pinned_ica == {
        "ana": ("Singaporean", {}),
        "cara": ("Indonesian", {"nationality": newer.id}),
    }


async def test_lists_graph_comparison_snapshot_and_tools_show_each_readers_values(
    settings: Settings, client_as: Clients, qa_fixture: None
) -> None:
    seen: dict[str, dict[str, Any]] = {}
    for reader in READERS:
        client = client_as(reader)

        # When each reader lists people, reads a graph slice, compares P1 with P2 and reads the
        # ontology
        listed = await client.get("/api/objects", params={"kind": "person"})
        graph = await client.post("/api/graph", json={"node_ids": ["P1"]})
        compared = await client.post(
            "/api/objects/compare", json={"left_id": "P1", "right_id": "P2"}
        )
        ontology = await client.get("/api/ontology")
        for answer in (listed, graph, compared, ontology):
            assert answer.status_code == 200, answer.text
        row = next(r for r in compared.json()["rows"] if r["property"] == "nationality")
        seen[reader] = {
            "list": next(o for o in listed.json()["items"] if o["id"] == "P1")["properties"],
            "graph": next(o for o in graph.json()["objects"] if o["id"] == "P1")["properties"],
            "compare": row["left"]["value"],
            "ontology": next(o for o in ontology.json()["objects"] if o["id"] == "P1")[
                "properties"
            ],
        }

    # And each reader's assistant tools inspect P1 and query the people
    database = Database(settings)
    try:
        async with database.sessions() as session:
            workspace = await load_workspace(session)
            for reader in READERS:
                member = await require_member(session, Identity(id=reader))
                scope = IngestionSession(
                    session,
                    settings,
                    member,
                    workspace,
                    await source_policy.visibility_for(session, member),
                )
                inspected, _ = await inspect_object(
                    scope, AnalyticalToolCall(tool="inspect_object", object_id="P1")
                )
                queried, context = await query_objects(
                    scope,
                    AnalyticalToolCall(
                        tool="query_objects", object_set='{"kind":"base","types":["person"]}'
                    ),
                )
                assert not (isinstance(context, dict) and "error" in context), context
                seen[reader]["inspect_object"] = json_object(
                    json_object(inspected[0].data)["object"]
                )["properties"]
                seen[reader]["query_objects"] = next(
                    json_object(item.data)["properties"]
                    for item in queried
                    if json_object(item.data)["id"] == "P1"
                )
    finally:
        await database.close()

    # Then every surface shows ana SPF's Singaporean and cara the ICA primary
    expected = {
        reader: {
            "list": {"nationality": value},
            "graph": {"nationality": value},
            "compare": value,
            "ontology": {"nationality": value},
            "inspect_object": {"nationality": value},
            "query_objects": {"nationality": value},
        }
        for reader, value in (("ana", "Singaporean"), ("cara", "Indonesian"))
    }
    assert seen == expected


async def test_a_visible_objects_hidden_alias_never_matches_search(
    settings: Settings, client_as: Clients, qa_fixture: None
) -> None:
    # Given an ICA alias of P1, newer than its SPF name
    alias = PropertyAssertion(
        id="P1-name-ica",
        object_id="P1",
        property_name="name",
        value="Ada Lim Wei Ling",
        data_source_id="seed-ica",
        source_date=date(2026, 3, 2),
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await add_assertions(session, [alias], CAUSE)
    finally:
        await database.close()
    ana, cara = client_as("ana"), client_as("cara")

    # When each reader reads P1 and searches for the alias and for the SPF name
    searches = {
        (reader, words): await client.get("/api/objects", params={"q": words})
        for reader, client in (("ana", ana), ("cara", cara))
        for words in ("Wei Ling", "Ada Lim")
    }
    for answer in searches.values():
        assert answer.status_code == 200, answer.text
    names = {
        key: [(item["id"], item["name"]) for item in answer.json()["items"]]
        for key, answer in searches.items()
    }

    # Then cara's P1 is named by the alias and found by it
    assert (await detail(cara, "P1"))["object"]["name"] == "Ada Lim Wei Ling"
    assert names[("cara", "Wei Ling")] == [("P1", "Ada Lim Wei Ling")]

    # And ana's P1 keeps its SPF name, which finds it, while the alias finds nothing
    assert (await detail(ana, "P1"))["object"]["name"] == "Ada Lim"
    assert names[("ana", "Ada Lim")] == [("P1", "Ada Lim")]
    assert names[("ana", "Wei Ling")] == []


async def test_violations_show_only_on_readable_values(
    settings: Settings, client_as: Clients, qa_fixture: None
) -> None:
    # Given a violation on P1's nationality, whose primary value is ICA's
    database = Database(settings)
    try:
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO ontology_violations (record_kind, record_id, property, rule, "
                    "detail) VALUES ('object', 'P1', 'nationality', 'kind', CAST(:detail AS jsonb))"
                ),
                {"detail": json.dumps({"message": "Nationality must be text"})},
            )
    finally:
        await database.close()

    # When ana and cara read P1 and ask for the objects with violations
    details = {reader: await detail(client_as(reader), "P1") for reader in READERS}
    flagged = {
        reader: await client_as(reader).post(
            "/api/object-sets/query", json={"set": {"kind": "base", "violations": True}}
        )
        for reader in READERS
    }
    for answer in flagged.values():
        assert answer.status_code == 200, answer.text

    # Then cara, who reads the ICA value, sees the violation, and ana sees none
    assert {reader: body["violations"] for reader, body in details.items()} == {
        "ana": [],
        "cara": [
            {"property": "nationality", "rule": "kind", "message": "Nationality must be text"}
        ],
    }

    # And ana's violations set leaves P1 out
    assert {
        reader: [item["id"] for item in answer.json()["items"]]
        for reader, answer in flagged.items()
    } == {"ana": [], "cara": ["P1"]}
