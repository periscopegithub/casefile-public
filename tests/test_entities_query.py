"""Task 18: POST /api/entities/query pages one type's objects with readable values only."""

from collections.abc import Callable
from datetime import date
from typing import Any

import httpx
import org_fixture
import pytest
from entities_support import (
    AHMAD,
    ANA_KPIS,
    ANA_LABELS,
    ANA_SOURCES,
    PERSON_COLUMNS,
    TAN,
    TANS_VEHICLE,
    TANS_VIN,
    UNKNOWN_TYPE,
    UNSORTABLE,
    candidate,
    containing,
    db_order,
    entities,
    every_row,
    names_then_ids,
    needs_a_member,
    ok,
    plant,
    runs,
    seeded_ids,
    visible_for,
)
from seed_support import seeded

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import ObjectRecord
from harbor.ontology_writes import Cause, create_objects

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
QUERY = "/api/entities/query"


@pytest.fixture
async def seeded_org(settings: Settings, org: org_fixture.Org) -> org_fixture.Org:
    await seeded(settings)
    return org


def nationality(row: dict[str, Any]) -> Any:
    return row["cells"].get("nationality", {}).get("value")


async def follow_nationality_then_name(settings: Settings, rows: list[dict[str, Any]]) -> None:
    present = [nationality(row) for row in rows if "nationality" in row["cells"]]
    missing = [row for row in rows if "nationality" not in row["cells"]]
    assert rows[: len(present)] == [row for row in rows if "nationality" in row["cells"]]
    assert present == await db_order(settings, present)
    for run in runs(rows[: len(present)], nationality):
        assert await names_then_ids(settings, run), [row["name"] for row in run]
    assert await names_then_ids(settings, missing), [row["name"] for row in missing]


async def test_cara_pages_forty_people_sorted_by_nationality(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the seeded workspace
    cara = client_as("cara")
    body = {"type_id": "person", "sort": "nationality", "order": "asc", "per_page": 25}

    # When cara reads both pages of people sorted by nationality
    first = ok(await cara.post(QUERY, json=body | {"page": 1}))
    second = ok(await cara.post(QUERY, json=body | {"page": 2}))

    # Then she pages all forty people, by nationality, missing last, ties by name then id
    assert (first["total"], len(first["items"])) == (40, 25)
    assert (second["total"], len(second["items"])) == (40, 15)
    rows = first["items"] + second["items"]
    ids = [row["id"] for row in rows]
    assert len(set(ids)) == 40
    assert set(ids) == seeded_ids("person")
    await follow_nationality_then_name(settings, rows)


async def test_cells_hold_the_d14_columns_readable_values_with_source_labels(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the seeded workspace
    cara = client_as("cara")

    # When cara searches the people for Tan Wei Ming
    page = await entities(cara, q="Tan Wei Ming")

    # Then the page and the row carry exactly the contract's fields
    assert list(page) == ["items", "total", "page", "per_page"]
    tan = next(row for row in page["items"] if row["id"] == TAN)
    assert list(tan) == ["id", "type_id", "name", "cells"]
    cells = tan["cells"]
    assert list(cells) == [key for key in PERSON_COLUMNS if key in cells]
    assert cells["name"] == {"value": "Tan Wei Ming", "source_label": "CNB Surveillance"}
    assert cells["nationality"] == {"value": "Singaporean", "source_label": "ICA"}
    assert cells["dateOfBirth"] == {"value": "1978-06-12", "source_label": "Ontograph seed"}

    # And every cell equals what the object detail shows her
    detail = ok(await cara.get(f"/api/objects/{TAN}"))
    shown, labels = detail["object"], detail["source_labels"]
    for key, cell in cells.items():
        if key == "name":
            value, source = shown["name"], shown["name_source_id"]
        else:
            value, source = shown["properties"][key], shown["property_sources"][key]
        assert cell == {"value": value, "source_label": labels[source]}, key


async def test_anas_sort_by_nationality_ignores_ica_values(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given two old SPF nationalities ana reads, beside the newer ICA ones she doesn't
    await plant(
        settings,
        candidate(TAN, "nationality", "Albanian", "seed-spf", date(2020, 1, 1)),
        candidate(AHMAD, "nationality", "Zambian", "seed-spf", date(2020, 1, 1)),
    )
    ana, cara = client_as("ana"), client_as("cara")
    body = {"sort": "nationality"}

    # When ana sorts her people by nationality, ascending and descending
    ascending = await entities(ana, **body, order="asc")
    descending = await entities(ana, **body, order="desc")

    # Then only her SPF values order them, the rest follow by name, ties ascending
    assert ascending["total"] == 21
    up, down = ascending["items"], descending["items"]
    assert [row["id"] for row in up[:2]] == [TAN, AHMAD]
    assert [row["id"] for row in down[:2]] == [AHMAD, TAN]
    assert await names_then_ids(settings, up[2:])
    assert [row["id"] for row in down[2:]] == [row["id"] for row in up[2:]]
    shown = {row["id"]: row["cells"]["nationality"] for row in up if "nationality" in row["cells"]}
    assert shown == {
        TAN: {"value": "Albanian", "source_label": "SPF"},
        AHMAD: {"value": "Zambian", "source_label": "SPF"},
    }

    # And cara still reads Tan's ICA nationality
    caras = await entities(cara, q="Tan Wei Ming")
    tan = next(row for row in caras["items"] if row["id"] == TAN)
    assert tan["cells"]["nationality"] == {"value": "Singaporean", "source_label": "ICA"}


async def test_anas_totals_count_only_objects_whose_name_she_reads(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the seeded workspace and the objects ana can name
    ana = client_as("ana")
    nameable = visible_for(ANA_SOURCES)

    for type_id, _, count in ANA_KPIS:
        # When ana pages each type
        page = await entities(ana, type_id=type_id)

        # Then the total counts only the objects she can name, with her labels only
        assert page["total"] == count, type_id
        assert len(page["items"]) == count, type_id
        for row in page["items"]:
            assert row["id"] in nameable, row["id"]
            for key, cell in row["cells"].items():
                assert cell["source_label"] in ANA_LABELS, (row["id"], key, cell)


async def test_q_matches_the_types_search_fields_ignoring_case(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the seeded workspace
    cara = client_as("cara")

    # When cara searches people by an upper-case nationality, and by a lower-case name
    singaporeans = await every_row(cara, q="SINGAPOREAN")
    tans = await every_row(cara, q="tan wei")

    # Then the people's search fields (name, nationality) match, ignoring case
    assert {row["id"] for row in singaporeans} == containing(
        "person", ("name", "nationality"), "singaporean"
    )
    assert TAN in {row["id"] for row in tans}

    # And a vehicle's VIN, one of its search fields, finds that vehicle
    vehicles = await every_row(cara, type_id="vehicle", q=TANS_VIN)
    found = {row["id"] for row in vehicles}
    assert TANS_VEHICLE in found
    assert found == containing("vehicle", ("make", "model", "vin", "licensePlate"), TANS_VIN)


async def test_an_ica_only_alias_finds_nothing_for_ana(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given an older ICA alias of Tan, which cara reads and ana doesn't
    await plant(settings, candidate(TAN, "name", "Ah Ming Tan", "seed-ica", date(2023, 1, 1)))

    # When cara and ana search people for the alias
    caras = await entities(client_as("cara"), q="ah ming tan")
    anas = await entities(client_as("ana"), q="ah ming tan")

    # Then cara finds Tan under his displayed name, and ana finds nothing
    assert caras["total"] == 1
    assert [(row["id"], row["name"]) for row in caras["items"]] == [(TAN, "Tan Wei Ming")]
    assert (anas["total"], anas["items"]) == (0, [])


async def test_percent_and_underscore_match_only_themselves(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given a name candidate of Ahmad holding % and _
    await plant(settings, candidate(AHMAD, "name", "100%_sure", "seed-spf", date(2019, 1, 1)))
    cara = client_as("cara")

    for q in ("%", "_", "0%_s"):
        # When cara searches people for the wildcard characters
        page = await entities(cara, q=q)

        # Then they match only themselves
        assert [row["id"] for row in page["items"]] == [AHMAD], q
        assert page["total"] == 1, q


async def test_an_explicit_null_sorts_last_in_both_directions(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given Ahmad's newest nationality, an explicit null
    await plant(settings, candidate(AHMAD, "nationality", None, "seed-spf", date(2026, 1, 1)))
    cara = client_as("cara")

    for order in ("asc", "desc"):
        # When cara sorts people by nationality
        rows = await every_row(cara, sort="nationality", order=order)

        # Then Ahmad has no nationality cell and sorts after every row that has one
        with_value = [i for i, row in enumerate(rows) if "nationality" in row["cells"]]
        ahmad = next(i for i, row in enumerate(rows) if row["id"] == AHMAD)
        assert "nationality" not in rows[ahmad]["cells"], order
        assert with_value, order
        assert ahmad > max(with_value), order
        assert with_value == list(range(len(with_value))), order


async def test_the_default_order_is_the_name_then_the_id(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given a second person named Tan Wei Ming
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await create_objects(
                session,
                [
                    ObjectRecord(
                        id="t18-twin",
                        type_id="person",
                        name="Tan Wei Ming",
                        name_source_id="seed-spf",
                    )
                ],
                Cause("test", "test", "task-18", "seed-spf"),
            )
    finally:
        await database.close()
    cara = client_as("cara")

    # When cara pages people without a sort, and by name descending
    plain = await every_row(cara)
    backwards = await every_row(cara, sort="name", order="desc")

    # Then names order them and ties ascend by id, whichever the direction
    assert len(plain) == 41
    assert await names_then_ids(settings, plain)
    assert await names_then_ids(settings, backwards, descending=True)
    for rows in (plain, backwards):
        ids = [row["id"] for row in rows]
        assert ids.index("t18-twin") == ids.index(TAN) + 1


async def test_the_order_is_ignored_without_a_sort(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the seeded workspace
    cara = client_as("cara")

    # When cara pages people without a sort, ascending and descending
    up = await every_row(cara, order="asc")
    down = await every_row(cara, order="desc")

    # Then both are the name order
    assert [row["id"] for row in up] == [row["id"] for row in down]


async def test_sorting_by_a_column_that_is_not_sortable_is_422(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the seeded workspace
    cara = client_as("cara")

    for type_id, sort in (
        ("person", "gender"),
        ("person", "nope"),
        ("person", ""),
        ("vehicle", "name"),
    ):
        # When cara sorts by a column that isn't sortable
        response = await cara.post(QUERY, json={"type_id": type_id, "sort": sort})

        # Then the query is refused with the sort sentence
        assert response.status_code == 422, (type_id, sort, response.text)
        assert response.json() == UNSORTABLE, (type_id, sort)


async def test_an_unknown_type_is_422(seeded_org: org_fixture.Org, client_as: Clients) -> None:
    # When cara queries a type that doesn't exist
    response = await client_as("cara").post(QUERY, json={"type_id": "spaceship"})

    # Then it is refused with the unknown-type sentence
    assert response.status_code == 422, response.text
    assert response.json() == UNKNOWN_TYPE


async def test_the_body_is_strict(org: org_fixture.Org, client_as: Clients) -> None:
    # Given a valid body
    cara = client_as("cara")
    body = {"type_id": "person", "page": 1, "per_page": 25}

    for changed in (
        {"extra": 1},
        {"per_page": 20},
        {"page": 0},
        {"order": "up"},
        {"q": "x" * 201},
    ):
        # When one field is outside the contract
        response = await cara.post(QUERY, json=body | changed)

        # Then FastAPI refuses the body
        assert response.status_code == 422, (changed, response.text)


async def test_a_q_holding_a_nul_character_is_422(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    for q in ("\x00", "x\x00y"):
        # When cara queries people with text holding a NUL character
        response = await client_as("cara").post(QUERY, json={"type_id": "person", "q": q})

        # Then FastAPI refuses the body before it reaches the database
        assert response.status_code == 422, (q, response.text)


async def test_a_type_id_holding_a_nul_character_is_422(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    for type_id in ("\x00", "per\x00son", "person\x00"):
        # When cara queries a type id holding a NUL character
        response = await client_as("cara").post(QUERY, json={"type_id": type_id})

        # Then FastAPI refuses the body before it reaches the database
        assert response.status_code == 422, (type_id, response.text)


async def test_a_page_past_the_end_keeps_the_total(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When cara reads the third page of 25 people
    page = await entities(client_as("cara"), page=3, per_page=25)

    # Then it is empty and still counts all forty
    assert (page["items"], page["total"], page["page"], page["per_page"]) == ([], 40, 3, 25)


async def test_the_query_needs_a_member(org: org_fixture.Org, client_as: Clients) -> None:
    # Then no token is 401, and zoe (no Team) gets the D6 sentence
    await needs_a_member(client_as, "POST", QUERY, {"type_id": "person"})
