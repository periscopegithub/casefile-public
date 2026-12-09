"""Task 18: GET /api/entities/search lists readable names, 5 per type and 40 in all."""

from collections.abc import Callable
from datetime import date
from typing import Any, Final

import httpx
import org_fixture
import pytest
from entities_support import (
    ANA_SOURCES,
    TAN,
    candidate,
    containing,
    names_then_ids,
    needs_a_member,
    ok,
    plant,
    runs,
    visible_for,
)
from seed_support import seeded

from harbor.config import Settings
from harbor.entities import RankedHit, take_hits

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
SEARCH: Final = "/api/entities/search"
TYPE_ORDER: Final = (
    "person",
    "organization",
    "vehicle",
    "account",
    "phone",
    "address",
    "case_record",
    "text",
)
DTAC_PHONE: Final = "cmnytbpvs006qn4d2xevk74bt"


@pytest.fixture
async def seeded_org(settings: Settings, org: org_fixture.Org) -> org_fixture.Org:
    await seeded(settings)
    return org


async def search(client: httpx.AsyncClient, q: str) -> list[dict[str, Any]]:
    return ok(await client.get(SEARCH, params={"q": q}))["items"]


async def test_search_lists_at_most_five_per_type_in_presentation_order(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When cara searches for "a"
    hits = await search(client_as("cara"), "a")

    # Then each hit is an id, a type and a name
    assert hits
    assert len(hits) <= 40
    for hit in hits:
        assert list(hit) == ["id", "type_id", "name"], hit

    # And the hits come in contiguous type groups of at most five, in presentation order
    groups = runs(hits, lambda hit: hit["type_id"])
    types = [group[0]["type_id"] for group in groups]
    assert len(set(types)) == len(types), types
    assert types == [t for t in TYPE_ORDER if t in types]
    for group in groups:
        assert len(group) <= 5, group[0]["type_id"]
        assert await names_then_ids(settings, group), group


def test_take_hits_caps_each_type_at_five_and_the_total_at_forty() -> None:
    # Given nine types with six ranked hits each, out of order
    names = [f"t{n}" for n in range(1, 10)]
    hits = sorted(
        (
            RankedHit(id=f"{t}-{rank}", type_id=t, name=f"{t} {rank}", rank=rank)
            for t in names
            for rank in range(1, 7)
        ),
        key=lambda hit: (-hit.rank, hit.type_id[::-1]),
    )

    # When every type is in the order
    taken = take_hits(hits, names)

    # Then the first eight types give five each, ranks 1-5, and the cut at 40 drops the ninth
    assert [(h.type_id, h.id) for h in taken] == [
        (t, f"{t}-{rank}") for t in names[:8] for rank in range(1, 6)
    ]

    # When a type is absent from the order
    order = [t for t in reversed(names) if t != "t3"]
    taken = take_hits(hits, order)

    # Then it takes no part, and the others follow the order given
    assert [(h.type_id, h.id) for h in taken] == [
        (t, f"{t}-{rank}") for t in order for rank in range(1, 6)
    ]
    assert [list(h.model_dump()) for h in taken[:1]] == [["id", "type_id", "name"]]


async def test_an_ica_only_alias_returns_nothing_for_ana(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given an older ICA alias of Tan, which cara reads and ana doesn't
    await plant(settings, candidate(TAN, "name", "Ah Ming Tan", "seed-ica", date(2023, 1, 1)))

    # When cara and ana search for the alias
    caras = await search(client_as("cara"), "Ah Ming Tan")
    anas = ok(await client_as("ana").get(SEARCH, params={"q": "Ah Ming Tan"}))

    # Then cara finds Tan under his displayed name, and ana finds nothing
    assert caras == [{"id": TAN, "type_id": "person", "name": "Tan Wei Ming"}]
    assert anas == {"items": []}


async def test_ana_finds_only_names_she_reads(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the objects ana can name
    ana, cara = client_as("ana"), client_as("cara")
    nameable = visible_for(ANA_SOURCES)

    # When ana and cara search for "Tan"
    anas = await search(ana, "Tan")
    caras = await search(cara, "Tan")

    # Then ana's hits are objects she can name, under the names she reads
    assert anas
    for hit in anas:
        assert hit["id"] in nameable, hit
        assert hit["name"] == ok(await ana.get(f"/api/objects/{hit['id']}"))["object"]["name"]

    # And cara finds at least one object ana can't
    assert {hit["id"] for hit in caras} - {hit["id"] for hit in anas}


async def test_search_reads_each_types_search_fields(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the seeded workspace
    cara = client_as("cara")

    # When cara searches for a carrier, and for a nationality
    carriers = await search(cara, "DTAC")
    nationals = await search(cara, "Thai")

    # Then a phone's carrier finds that phone, and a person's nationality that person
    assert [hit["id"] for hit in carriers if hit["type_id"] == "phone"] == [DTAC_PHONE]
    thai = containing("person", ("name", "nationality"), "thai")
    assert len(thai) == 4
    people = [hit["id"] for hit in nationals if hit["type_id"] == "person"]
    assert sorted(people) == sorted(thai)


async def test_a_blank_q_lists_nothing(seeded_org: org_fixture.Org, client_as: Clients) -> None:
    for q in ("", "   "):
        # When cara searches for nothing
        response = await client_as("cara").get(SEARCH, params={"q": q})

        # Then nothing is listed
        assert (response.status_code, response.json()) == (200, {"items": []}), q


async def test_a_q_over_200_characters_is_422(org: org_fixture.Org, client_as: Clients) -> None:
    # When cara searches for 201 characters
    response = await client_as("cara").get(SEARCH, params={"q": "x" * 201})

    # Then FastAPI refuses the query
    assert response.status_code == 422, response.text


async def test_a_q_holding_a_nul_character_is_422(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    for q in ("\x00", "x\x00y"):
        # When cara searches for text holding a NUL character
        response = await client_as("cara").get(SEARCH, params={"q": q})

        # Then FastAPI refuses the query before it reaches the database
        assert response.status_code == 422, (q, response.text)


async def test_search_needs_a_member(org: org_fixture.Org, client_as: Clients) -> None:
    # Then no token is 401, and zoe (no Team) gets the D6 sentence
    await needs_a_member(client_as, "GET", f"{SEARCH}?q=Tan")
