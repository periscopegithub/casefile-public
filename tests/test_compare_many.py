"""Task 18: POST /api/objects/compare-many sets 2 to 10 objects side by side."""

from collections.abc import Callable
from datetime import date
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from entities_support import (
    AHMAD,
    ANA_LABELS,
    FIRST_CASE,
    OBJECT_NOT_FOUND,
    PERSON_COLUMNS,
    PERSON_LABELS,
    SOMCHAI,
    TAN,
    TAN_SOMCHAI_TEXT,
    TANS_PHONE,
    candidate,
    needs_a_member,
    ok,
    plant,
    seed,
)
from seed_support import seeded

from harbor.config import Settings

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
COMPARE: Final = "/api/objects/compare-many"
LIMIT: Final = {"detail": "Compare 2 to 10 entities."}
PHONE_COLUMNS: Final = ("number", "carrier", "phoneType")
PHONE_LABELS: Final = ("Number", "Carrier", "Type")


@pytest.fixture
async def seeded_org(settings: Settings, org: org_fixture.Org) -> org_fixture.Org:
    await seeded(settings)
    return org


async def compare(client: httpx.AsyncClient, *ids: str) -> dict[str, Any]:
    return ok(await client.post(COMPARE, json={"object_ids": list(ids)}))


def row(result: dict[str, Any], key: str) -> dict[str, Any]:
    return next(item for item in result["rows"] if item["property"] == key)


def value_of(result: dict[str, Any], key: str, object_id: str) -> Any:
    for value in row(result, key)["values"]:
        if value is not None and value["object_id"] == object_id:
            return value
    return None


def definition_label(type_id: str, key: str) -> str:
    ontology = seed().workspace.ontology
    if ontology is None:
        raise AssertionError("The seed has no ontology")
    definition = next(t for t in ontology.object_types if t.id == type_id)
    return next(p.label for p in definition.properties if p.name == key)


async def test_compare_needs_2_to_10_distinct_entities(
    org: org_fixture.Org, client_as: Clients
) -> None:
    cara = client_as("cara")
    for ids in ([], [TAN], [f"OBJ-{n}" for n in range(11)], [TAN, TAN]):
        # When cara compares too few, too many or repeated ids
        response = await cara.post(COMPARE, json={"object_ids": ids})

        # Then the comparison is refused with the limit sentence
        assert response.status_code == 422, (ids, response.text)
        assert response.json() == LIMIT, ids

    # And an extra body key is FastAPI's own 422
    extra = await cara.post(COMPARE, json={"object_ids": [TAN, SOMCHAI], "extra": 1})
    assert extra.status_code == 422, extra.text
    assert extra.json() != LIMIT


async def test_an_id_holding_a_nul_character_is_422(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    for ids in ([TAN, "a\x00b"], ["a\x00", "b"], [f"OBJ-{n}\x00" for n in range(11)]):
        # When cara compares ids one of which holds a NUL character
        response = await client_as("cara").post(COMPARE, json={"object_ids": ids})

        # Then FastAPI refuses the body before it reaches the database
        assert response.status_code == 422, (ids, response.text)
        assert response.json() != LIMIT, ids


async def test_three_people_compare_side_by_side(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When cara compares three people
    result = await compare(client_as("cara"), TAN, SOMCHAI, AHMAD)

    # Then the objects come in request order with their names
    assert result["objects"] == [
        {"id": TAN, "type_id": "person", "name": "Tan Wei Ming"},
        {"id": SOMCHAI, "type_id": "person", "name": "Somchai Rattanakorn"},
        {"id": AHMAD, "type_id": "person", "name": "Ahmad bin Ismail"},
    ]

    # And the person columns lead the rows, each row with one value per object
    rows = result["rows"]
    assert [(r["property"], r["label"]) for r in rows[:6]] == list(
        zip(PERSON_COLUMNS, PERSON_LABELS, strict=True)
    )
    assert all(len(r["values"]) == 3 for r in rows)
    for r in rows:
        ids = [v["object_id"] for v in r["values"] if v is not None]
        assert ids == [i for i in (TAN, SOMCHAI, AHMAD) if i in ids], r["property"]
    assert value_of(result, "nationality", TAN) == {
        "object_id": TAN,
        "value": "Singaporean",
        "source_label": "ICA",
        "source_date": "2024-02-01",
    }

    # And an extra row is listed only when some object shows a value, and there is no pair
    assert all(any(v is not None for v in r["values"]) for r in rows[6:])
    assert "pair" not in result


async def test_two_entities_get_paths_and_common_neighbours(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the seeded workspace
    cara = client_as("cara")

    # When cara compares Tan and Somchai, and asks the pair comparison
    result = await compare(cara, TAN, SOMCHAI)
    pairwise = ok(
        await cara.post("/api/objects/compare", json={"left_id": TAN, "right_id": SOMCHAI})
    )

    # Then a path through their common Text is found
    pair = result["pair"]
    assert pair["status"] == "found"
    path = pair["paths"][0]
    assert [o["id"] for o in path["objects"]] == [TAN, TAN_SOMCHAI_TEXT, SOMCHAI]
    assert len(path["link_ids"]) == 2

    # And the common neighbours are the comparison service's
    common = [o["id"] for o in pair["common_neighbours"]]
    assert common == [o["id"] for o in pairwise["linked_to_both"]]
    assert TAN_SOMCHAI_TEXT in common
    assert pair["common_truncated"] is False


async def test_a_hidden_id_answers_like_an_unknown_id(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given a case ana can't see, and an id nobody has
    ana = client_as("ana")

    # When ana compares Tan with each
    hidden = await ana.post(COMPARE, json={"object_ids": [TAN, FIRST_CASE]})
    unknown = await ana.post(COMPARE, json={"object_ids": [TAN, str(uuid4())]})

    # Then both answers are the same 404
    assert (hidden.status_code, hidden.json()) == (404, OBJECT_NOT_FOUND)
    without_date = [
        {k: v for k, v in response.headers.items() if k != "date"} for response in (hidden, unknown)
    ]
    assert (hidden.status_code, hidden.content) == (unknown.status_code, unknown.content)
    assert without_date[0] == without_date[1]

    # And cara, who sees the case, compares them
    cara = await client_as("cara").post(COMPARE, json={"object_ids": [TAN, FIRST_CASE]})
    assert cara.status_code == 200, cara.text


async def test_ana_sees_only_her_values(seeded_org: org_fixture.Org, client_as: Clients) -> None:
    # When ana compares Tan and Ahmad
    result = await compare(client_as("ana"), TAN, AHMAD)

    # Then every value she sees comes from her sources, and neither nationality shows
    for r in result["rows"]:
        for value in r["values"]:
            if value is not None:
                assert value["source_label"] in ANA_LABELS, (r["property"], value)
    assert row(result, "nationality")["values"] == [None, None]


async def test_mixed_types_union_their_columns(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When cara compares Tan with the phone he uses
    result = await compare(client_as("cara"), TAN, TANS_PHONE)

    # Then the person columns come first, then the phone columns
    rows = result["rows"]
    assert [(r["property"], r["label"]) for r in rows[:9]] == [
        *zip(PERSON_COLUMNS, PERSON_LABELS, strict=True),
        *zip(PHONE_COLUMNS, PHONE_LABELS, strict=True),
    ]

    # And every later row is an extra, labelled by the first definition that declares it
    columns = {*PERSON_COLUMNS, *PHONE_COLUMNS}
    extras = rows[9:]
    assert extras
    assert all(r["property"] not in columns for r in extras)
    assert len({r["property"] for r in rows}) == len(rows)
    aliases = row(result, "aliases")
    assert aliases["label"] == definition_label("person", "aliases")
    assert rows.index(aliases) > 8

    # And each object shows nothing in the other type's columns
    for key in PHONE_COLUMNS:
        assert row(result, key)["values"][0] is None, key
    for key in PERSON_COLUMNS:
        assert row(result, key)["values"][1] is None, key


async def test_source_date_comes_from_the_displayed_candidate(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given an old SPF nationality of Tan beside the newer ICA one
    await plant(settings, candidate(TAN, "nationality", "Albanian", "seed-spf", date(2020, 1, 1)))

    # When ana and cara compare Tan and Ahmad
    anas = await compare(client_as("ana"), TAN, AHMAD)
    caras = await compare(client_as("cara"), TAN, AHMAD)

    # Then each reader's value and date are her displayed candidate's
    assert value_of(anas, "nationality", TAN) == {
        "object_id": TAN,
        "value": "Albanian",
        "source_label": "SPF",
        "source_date": "2020-01-01",
    }
    assert value_of(caras, "nationality", TAN) == {
        "object_id": TAN,
        "value": "Singaporean",
        "source_label": "ICA",
        "source_date": "2024-02-01",
    }


async def test_compare_needs_a_member(org: org_fixture.Org, client_as: Clients) -> None:
    # Then no token is 401, and zoe (no Team) gets the D6 sentence
    await needs_a_member(client_as, "POST", COMPARE, {"object_ids": [TAN, SOMCHAI]})
