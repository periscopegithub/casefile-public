"""The two-object comparison behind the graph's Compare tab and the assistant's compare_objects.

The viewer reads neither the Secret nor the Sensitive source, so their records are absent from its
comparison. Values compare as canonical JSON, so true, 1, 1.0 and "1" all differ.
"""

import json
from collections.abc import AsyncIterator
from hashlib import sha256
from typing import Any, Final

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from pydantic import ValidationError
from sqlalchemy import Select, text
from type_change_support import SECRET_SOURCE

from harbor import object_comparison, org_store
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.ids import stable_id
from harbor.object_comparison_contracts import ComparisonRequest
from harbor.ontology_contracts import (
    EndpointPair,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyAssertion,
    PropertyDefinition,
    PropertyValue,
    SourceReference,
)
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.ontology_writes import ROOT_SOURCE, Cause, canonical
from harbor.schemas import Evidence, Workspace, WorkspaceMeta
from harbor.source_policy import visibility_for
from harbor.store import save_workspace_with_ontology

pytestmark = pytest.mark.anyio
VIEWER = "compare-viewer"
API = "/api/objects/compare"
SENSITIVE: Final = "seed-sensitive"
TEXTS = {
    "EV1": "Register: Left and Right both list Leeds. Alias R. Bravo and Alpha are places.",
    "EV2": "Second register: Leeds again, then York, then Hull.",
    "EV-SECRET": "secret-compare-token: Leeds, rank 3, a hidden place.",
    "EV-SENSITIVE": "sensitive-compare-token: Leeds, rank 3.",
}
SOURCES = {"EV-SECRET": SECRET_SOURCE, "EV-SENSITIVE": SENSITIVE}
# Everything only a reader of the Secret or the Sensitive source may see.
WITHHELD = (
    SECRET_SOURCE,
    SENSITIVE,
    "EV-SECRET",
    "EV-SENSITIVE",
    "compare-token",
    "HIDDEN",
    "A-L-city-P",
    "A-L-city-S",
    "A-L-rank-P",
    "A-L-rank-S",
)


def prop(name: str, kind: str) -> PropertyDefinition:
    return PropertyDefinition.model_validate(
        {"name": name, "label": name.title(), "kind": kind, "nullable": True}
    )


def source(evidence_id: str, quote: str) -> SourceReference:
    content = TEXTS[evidence_id]
    assert quote in content
    return SourceReference(
        evidence_id=evidence_id,
        version=1,
        sha256=sha256(content.encode()).hexdigest(),
        locator="lines 1-end",
        quote=quote,
    )


def asserted(
    assertion_id: str, object_id: str, name: str, value: PropertyValue, evidence_id: str, quote: str
) -> PropertyAssertion:
    return PropertyAssertion(
        id=assertion_id,
        object_id=object_id,
        property_name=name,
        value=value,
        source=source(evidence_id, quote),
        data_source_id=SOURCES.get(evidence_id, ""),
    )


def given(object_id: str, name: str, value: PropertyValue) -> str:
    """The candidate the writer records for a value an object gives that no assertion records."""
    return stable_id("value", object_id, name, canonical(value), ROOT_SOURCE)


def link(
    link_id: str, source_id: str, target_id: str, evidence_id: str = "EV1", **extra: Any
) -> LinkRecord:
    return LinkRecord(
        id=link_id,
        type_id="linked",
        source_id=source_id,
        target_id=target_id,
        evidence_ids=[evidence_id],
        **extra,
    )


def place(object_id: str, name: str, **extra: Any) -> ObjectRecord:
    return ObjectRecord(id=object_id, type_id="place", name=name, **extra)


ALPHA = {
    "alias": "text",
    "city": "text",
    "code": "text",
    "flag": "boolean",
    "memo": "text",
    "note": "text",
    "rank": "integer",
    "size": "integer",
}
BETA = ALPHA | {"code": "integer", "flag": "integer", "size": "number"}
NAMES = tuple(ALPHA)
TYPES = [
    ObjectType(id="alpha", label="Alpha", properties=[prop(n, k) for n, k in ALPHA.items()]),
    ObjectType(id="beta", label="Beta", properties=[prop(n, k) for n, k in BETA.items()]),
    ObjectType(id="place", label="Place", properties=[]),
]
KINDS = ("alpha", "beta", "place")
LINK_TYPES = [
    LinkType(
        id="linked",
        label="Linked",
        allowed_pairs=[EndpointPair(source=a, target=b) for a in KINDS for b in KINDS],
    )
]
OBJECTS = [
    ObjectRecord(
        id="L",
        type_id="alpha",
        name="Left",
        properties={
            "city": "Leeds",
            "code": "1",
            "flag": True,
            "memo": None,
            "note": None,
            "rank": 3,
            "size": 1,
        },
        source=source("EV1", "Left"),
        # The newest Leeds is the Secret source's; the pin keeps Leeds for every reader
        pinned={"city": "A-L-city-1"},
    ),
    ObjectRecord(
        id="R",
        type_id="beta",
        name="Right",
        properties={
            "alias": "R",
            "city": "Leeds",
            "code": 1,
            "flag": 1,
            "memo": None,
            "rank": 4,
            "size": 1.0,
        },
        source=source("EV1", "Right"),
    ),
    ObjectRecord(
        id="HIDDEN-OBJ",
        type_id="alpha",
        name="Hidden object",
        properties={"city": "Leeds"},
        source=source("EV-SECRET", "secret-compare-token"),
        name_source_id=SECRET_SOURCE,
        property_sources={"city": SECRET_SOURCE},
    ),
    place("N1", "Bravo", source=source("EV1", "Bravo")),
    place("N2", "Alpha"),
    place("N3", "Alpha"),
    place("N4", "Delta"),
    place(
        "N-HIDDEN",
        "Hidden place",
        source=source("EV-SECRET", "a hidden place"),
        name_source_id=SECRET_SOURCE,
    ),
]
ASSERTIONS = [
    asserted("A-L-city-1", "L", "city", "Leeds", "EV1", "Leeds"),
    asserted("A-L-city-2", "L", "city", "Leeds", "EV2", "Leeds again"),
    asserted("A-L-city-3", "L", "city", "York", "EV2", "York"),
    asserted("A-L-city-4", "L", "city", "Hull", "EV2", "Hull"),
    asserted("A-L-city-5", "L", "city", "York", "EV2", "then York"),
    asserted("A-L-city-P", "L", "city", "Leeds", "EV-SENSITIVE", "Leeds"),
    asserted("A-L-city-S", "L", "city", "Leeds", "EV-SECRET", "Leeds"),
    asserted("A-L-flag-1", "L", "flag", True, "EV1", "Left"),
    asserted("A-L-rank-P", "L", "rank", 3, "EV-SENSITIVE", "rank 3"),
    asserted("A-L-rank-S", "L", "rank", 3, "EV-SECRET", "rank 3"),
    *(asserted(f"A-R-alias-{i}", "R", "alias", "R", "EV1", "Alias R") for i in range(1, 7)),
    asserted("A-R-city-1", "R", "city", "Leeds", "EV1", "Leeds"),
    asserted("A-R-rank-1", "R", "rank", 9, "EV1", "Right"),
    asserted("A-R-size-1", "R", "size", 1.0, "EV1", "Right"),
    asserted("A-R-size-2", "R", "size", 1, "EV1", "Right"),
]
LINKS = [
    link("D-HIDDEN", "L", "R", "EV-SECRET", data_source_id=SECRET_SOURCE),
    link("D1", "L", "R", source=source("EV1", "Left and Right")),
    link("D2", "R", "L"),
    link("LN1", "L", "N1"),
    link("N1R", "N1", "R"),
    link("N2L", "N2", "L"),
    link("RN2", "R", "N2"),
    link("LN3", "L", "N3"),
    link("N3R", "N3", "R"),
    link("RN3", "R", "N3"),
    link("LN4", "L", "N4"),
    link("LNH", "L", "N-HIDDEN"),
    link("RNH", "R", "N-HIDDEN"),
    link("LSELF", "L", "L"),
]


async def seed(settings: Settings) -> None:
    evidence = [
        Evidence(
            id=evidence_id,
            title=evidence_id,
            kind="text",
            content=content,
            occurred_at="2024-01-01",
            sha256=sha256(content.encode()).hexdigest(),
            file_sha256=sha256(content.encode()).hexdigest(),
            data_source_id=SOURCES.get(evidence_id, ""),
        )
        for evidence_id, content in TEXTS.items()
    ]
    workspace = Workspace(
        meta=WorkspaceMeta(title="Compare", description="Two-object comparison tests"),
        evidence=evidence,
        hypotheses=[],
        ontology=OntologySnapshot(
            object_types=TYPES,
            link_types=LINK_TYPES,
            objects=OBJECTS,
            assertions=ASSERTIONS,
            links=LINKS,
        ),
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, "local-developer", "reviewer")
            await org_fixture.add_member(session, VIEWER, "investigator")
            # Registered after the members, so only the root Team reads them
            for label, source_id in (("Secret", SECRET_SOURCE), ("Sensitive", SENSITIVE)):
                registered = await org_fixture.register_source(
                    session, label, readers=(org_store.ROOT.id,)
                )
                assert registered == source_id
            await save_workspace_with_ontology(
                session, workspace, Cause("test", "setup", "compare")
            )
    finally:
        await database.close()


async def add_rows(
    settings: Settings, objects: list[str], links: list[tuple[str, str, str]]
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for object_id in objects:
                record = place(object_id, f"Bulk {object_id}", name_source_id=ROOT_SOURCE)
                session.add(
                    ObjectRow(
                        id=object_id,
                        type_id="place",
                        type_version=1,
                        name=record.name,
                        version=1,
                        payload=record.model_dump(mode="json"),
                        name_source_id=ROOT_SOURCE,
                        property_sources={},
                    )
                )
            await session.flush()
            for link_id, source_id, target_id in links:
                record = link(link_id, source_id, target_id, data_source_id=ROOT_SOURCE)
                session.add(
                    LinkRow(
                        id=link_id,
                        source_id=source_id,
                        target_id=target_id,
                        type_id="linked",
                        type_version=1,
                        version=1,
                        payload=record.model_dump(mode="json"),
                        data_source_id=ROOT_SOURCE,
                    )
                )
    finally:
        await database.close()


@pytest.fixture
async def seeded(settings: Settings) -> None:
    await seed(settings)


@pytest.fixture
async def viewer(settings: Settings, seeded: None) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, VIEWER) as other:
        yield other


async def compare(who: httpx.AsyncClient, left_id: str, right_id: str) -> dict[str, Any]:
    response = await who.post(API, json={"left_id": left_id, "right_id": right_id})
    assert response.status_code == 200, response.text
    return response.json()


def rows(body: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {row["property"]: row for row in body["rows"]}


def cited(assertion_id: str | None, evidence_id: str, quote: str) -> dict[str, Any]:
    return {
        "assertion_id": assertion_id,
        "evidence_id": evidence_id,
        "evidence_version": 1,
        "locator": "lines 1-end",
        "quote": quote,
    }


def ids(cell: dict[str, Any]) -> list[str]:
    return [item["assertion_id"] for item in cell["sources"]]


def own(object_id: str, name: str, value: PropertyValue, other_values: int = 0) -> dict[str, Any]:
    """The cell of a value no assertion records: its one candidate cites the object's source."""
    quote = {"L": "Left", "R": "Right"}[object_id]
    return {
        "value": value,
        "sources": [cited(given(object_id, name, value), "EV1", quote)],
        "other_values": other_values,
    }


def test_the_request_names_two_different_objects() -> None:
    # A valid request names two distinct ids of 1-80 characters and nothing else.
    assert ComparisonRequest(left_id="L", right_id="R").model_dump() == {
        "left_id": "L",
        "right_id": "R",
    }
    for bad in (
        {"left_id": "L", "right_id": "L"},
        {"left_id": "", "right_id": "R"},
        {"left_id": "L", "right_id": "x" * 81},
        {"left_id": "L", "right_id": "R", "extra": True},
        {"left_id": "L"},
    ):
        with pytest.raises(ValidationError):
            ComparisonRequest.model_validate(bad)


async def test_values_compare_as_canonical_json_including_their_type(
    viewer: httpx.AsyncClient,
) -> None:
    # Given two objects whose values look alike but differ in JSON type
    body = await compare(viewer, "L", "R")
    found = rows(body)
    # Then rows come sorted by property name and each look-alike pair is different
    assert [row["property"] for row in body["rows"]] == sorted(NAMES)
    assert {name: row["classification"] for name, row in found.items()} == {
        "alias": "right_only",
        "city": "same",
        "code": "different",
        "flag": "different",
        "memo": "same",
        "note": "left_only",
        "rank": "different",
        "size": "different",
    }
    shown = {
        name: (json.dumps(found[name]["left"]["value"]), json.dumps(found[name]["right"]["value"]))
        for name in ("code", "flag", "size")
    }
    assert shown == {"code": ('"1"', "1"), "flag": ("true", "1"), "size": ("1", "1.0")}


async def test_a_stored_null_differs_from_an_absent_property(viewer: httpx.AsyncClient) -> None:
    # Given a stored null on the left that the right lacks, and a null on both sides
    found = rows(await compare(viewer, "L", "R"))
    # Then the one-sided null is left_only, and null against null is the same
    assert found["note"] == {
        "property": "note",
        "classification": "left_only",
        "left": own("L", "note", None),
        "right": None,
    }
    assert found["memo"] == {
        "property": "memo",
        "classification": "same",
        "left": own("L", "memo", None),
        "right": own("R", "memo", None),
    }
    assert found["alias"]["left"] is None
    # And swapping the sides swaps the classification
    swapped = rows(await compare(viewer, "R", "L"))
    assert (swapped["note"]["classification"], swapped["alias"]["classification"]) == (
        "right_only",
        "left_only",
    )


async def test_sources_are_the_visible_assertions_that_record_the_displayed_value(
    viewer: httpx.AsyncClient,
) -> None:
    body = await compare(viewer, "L", "R")
    found = rows(body)
    # Each object carries its own source, which no assertion stands behind
    assert body["left"] == {
        "id": "L",
        "name": "Left",
        "type_id": "alpha",
        "type_version": 1,
        "version": 1,
        "source": cited(None, "EV1", "Left"),
    }
    assert body["right"]["source"]["quote"] == "Right"
    # A displayed value cites the visible assertions recording exactly it, quoted as stored;
    # assertions of other values count once per distinct value
    assert found["city"]["left"] == {
        "value": "Leeds",
        "sources": [cited("A-L-city-1", "EV1", "Leeds"), cited("A-L-city-2", "EV2", "Leeds again")],
        "other_values": 2,
    }
    assert ids(found["city"]["right"]) == ["A-R-city-1"]
    assert ids(found["flag"]["left"]) == ["A-L-flag-1"]
    # A float 1.0 is cited by the assertion of 1.0, never by one of the integer 1
    assert found["size"]["right"] | {"sources": ids(found["size"]["right"])} == {
        "value": 1.0,
        "sources": ["A-R-size-1"],
        "other_values": 1,
    }
    # A value that no assertion records is recorded by the object, under the object's source
    assert found["rank"]["right"] == own("R", "rank", 4, other_values=1)
    assert found["rank"]["left"] == own("L", "rank", 3)
    # At most five sources per value
    assert ids(found["alias"]["right"]) == [f"A-R-alias-{i}" for i in range(1, 6)]
    assert found["alias"]["right"]["other_values"] == 0


async def test_unreadable_assertions_leave_no_trace_in_the_comparison(
    viewer: httpx.AsyncClient, client: httpx.AsyncClient
) -> None:
    # Given assertions from the Secret and the Sensitive sources on the left object
    seen = await viewer.post(API, json={"left_id": "L", "right_id": "R"})
    # Then a reader of neither source gets no total, placeholder or token of them
    assert seen.status_code == 200, seen.text
    assert "restricted" not in seen.json()
    assert [token for token in WITHHELD if token in seen.text] == []
    # While a reader of both sources sees every source of the values it is shown
    held = await compare(client, "L", "R")
    assert "restricted" not in held
    found = rows(held)
    assert ids(found["city"]["left"]) == ["A-L-city-1", "A-L-city-2", "A-L-city-P", "A-L-city-S"]
    assert ids(found["rank"]["left"]) == ["A-L-rank-P", "A-L-rank-S", given("L", "rank", 3)]


async def test_objects_linked_to_both_in_any_direction_and_direct_links(
    viewer: httpx.AsyncClient, client: httpx.AsyncClient
) -> None:
    body = await compare(viewer, "L", "R")
    # Neighbours linked to both, whatever the direction, sorted by name then id; an object
    # linked to one side only, a self link and a hidden neighbour are left out
    assert body["linked_to_both"] == [
        {"id": "N2", "name": "Alpha", "type_id": "place", "source": None},
        {"id": "N3", "name": "Alpha", "type_id": "place", "source": None},
        {
            "id": "N1",
            "name": "Bravo",
            "type_id": "place",
            "source": cited(None, "EV1", "Bravo"),
        },
    ]
    # Links between the two objects are listed separately, by id, in either direction
    assert body["direct_links"] == [
        {
            "id": "D1",
            "type_id": "linked",
            "source_id": "L",
            "target_id": "R",
            "evidence_ids": ["EV1"],
            "source": cited(None, "EV1", "Left and Right"),
        },
        {
            "id": "D2",
            "type_id": "linked",
            "source_id": "R",
            "target_id": "L",
            "evidence_ids": ["EV1"],
            "source": None,
        },
    ]
    assert (body["linked_truncated"], body["links_truncated"]) == (False, False)
    # A holder also sees the hidden neighbour and the hidden direct link
    held = await compare(client, "L", "R")
    assert [item["id"] for item in held["linked_to_both"]] == ["N2", "N3", "N1", "N-HIDDEN"]
    assert [item["id"] for item in held["direct_links"]] == ["D-HIDDEN", "D1", "D2"]


async def test_more_than_100_objects_linked_to_both_are_cut_to_100(
    client: httpx.AsyncClient, settings: Settings, seeded: None
) -> None:
    # Given two objects sharing 101 neighbours
    shared = [f"C{i:03}" for i in range(101)]
    await add_rows(
        settings,
        ["A0", "B0", *shared],
        [(f"A-{i:03}", "A0", node) for i, node in enumerate(shared)]
        + [(f"B-{i:03}", node, "B0") for i, node in enumerate(shared)],
    )
    body = await compare(client, "A0", "B0")
    # Then the first 100 by name are listed and the cut is flagged
    assert [item["id"] for item in body["linked_to_both"]] == shared[:100]
    assert (body["linked_truncated"], body["links_truncated"]) == (True, False)


async def test_a_hub_object_is_read_up_to_500_links(
    client: httpx.AsyncClient, settings: Settings, seeded: None
) -> None:
    # Given a hub with 600 links, and a peer sharing the hub's first and last 50 neighbours
    spokes = [f"P{i:03}" for i in range(600)]
    peer = [spokes[0], *spokes[550:]]
    await add_rows(
        settings,
        ["HUB", "PEER", *spokes],
        [(f"HUB-{i:03}", "HUB", node) for i, node in enumerate(spokes)]
        + [(f"PEER-{node}", "PEER", node) for node in peer]
        + [("PEER-HUB", "PEER", "HUB")],
    )
    response = await client.post(API, json={"left_id": "HUB", "right_id": "PEER"})
    assert response.status_code == 200, response.text
    body = response.json()
    # Then only the hub's first 500 links by id are read: the last 50 shared neighbours are
    # missed, which links_truncated says, and the response stays small
    assert [item["id"] for item in body["linked_to_both"]] == ["P000"]
    assert (body["links_truncated"], body["linked_truncated"]) == (True, False)
    # The direct link beyond the hub's cap is still found through the peer's links
    assert [item["id"] for item in body["direct_links"]] == ["PEER-HUB"]
    assert len(response.content) < 64 * 1024


async def test_hidden_and_unknown_objects_are_indistinguishable(
    viewer: httpx.AsyncClient, settings: Settings
) -> None:
    # A hidden id and an unknown id give the same 404 body, on either side
    for hidden, unknown in (
        ({"left_id": "L", "right_id": "HIDDEN-OBJ"}, {"left_id": "L", "right_id": "no-such-id"}),
        ({"left_id": "HIDDEN-OBJ", "right_id": "R"}, {"left_id": "no-such-id", "right_id": "R"}),
    ):
        first, second = await viewer.post(API, json=hidden), await viewer.post(API, json=unknown)
        assert (first.status_code, first.text) == (second.status_code, second.text)
        assert (first.status_code, first.json()) == (404, {"detail": "Object not found"})
    # The same id twice is refused, and a viewer may compare two visible objects
    assert (await viewer.post(API, json={"left_id": "L", "right_id": "L"})).status_code == 422
    assert (await viewer.post(API, json={"left_id": "L", "right_id": "R"})).status_code == 200
    # The service raises one error for both, so the assistant tool cannot tell them apart either
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            visibility = await visibility_for(session, Identity(id=VIEWER))
            for right_id in ("HIDDEN-OBJ", "no-such-id"):
                with pytest.raises(object_comparison.ObjectNotFound):
                    await object_comparison.compare_objects(
                        session, visibility, ComparisonRequest(left_id="L", right_id=right_id)
                    )
    finally:
        await database.close()


async def test_the_same_request_gives_identical_bytes(
    viewer: httpx.AsyncClient, settings: Settings
) -> None:
    request = {"left_id": "L", "right_id": "R"}
    first, second = await viewer.post(API, json=request), await viewer.post(API, json=request)
    assert first.status_code == 200, first.text
    assert first.content == second.content
    # And the service the assistant calls returns the same data as the route
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            visibility = await visibility_for(session, Identity(id=VIEWER))
            result = await object_comparison.compare_objects(
                session, visibility, ComparisonRequest.model_validate(request)
            )
    finally:
        await database.close()
    assert result.model_dump(mode="json") == first.json()


async def test_a_slow_comparison_times_out_with_504(
    viewer: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given link reads that take longer than the statement timeout
    links_of = object_comparison.links_of

    def slow(*args: Any, **kwargs: Any) -> Select[Any]:
        return links_of(*args, **kwargs).where(text("(SELECT true FROM pg_sleep(0.2))"))

    monkeypatch.setattr(object_comparison, "links_of", slow)
    monkeypatch.setattr(object_comparison, "STATEMENT_TIMEOUT", "20ms")
    response = await viewer.post(API, json={"left_id": "L", "right_id": "R"})
    # Then the route answers 504 with a plain sentence
    assert (response.status_code, response.json()) == (504, {"detail": "Comparison took too long"})
