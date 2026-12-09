"""Task 18: GET /api/sources lists readable evidence; GET /api/sources/{id} shows one."""

from collections.abc import Callable
from typing import Any, Final

import httpx
import org_fixture
import pytest
from entities_support import (
    ALL_EVIDENCE,
    ANA_EVIDENCE,
    ANA_LABELS,
    TAN,
    db_order,
    needs_a_member,
    ok,
    runs,
)
from seed_support import seeded
from sqlalchemy import text

from harbor.config import Settings
from harbor.database import Database

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
SOURCES: Final = "/api/sources"
ITEM_KEYS: Final = ["id", "title", "kind", "occurred_at", "source_label"]
DOCUMENT_KEYS: Final = [
    "id",
    "title",
    "kind",
    "content",
    "occurred_at",
    "locator",
    "version",
    "sha256",
    "file_sha256",
    "entity_ids",
    "data_source_id",
    "source_label",
]
SUSPECT_EDGE: Final = "JD-cmnytbpyh00j3n4d27yhqdae6"  # Tan SUSPECT_IN a case ana can't see
SUSPECT_CASE: Final = "cmnytbpwn00b0n4d26bctdyw3"
EVIDENCE_NOT_FOUND: Final = {"detail": "Evidence not found"}
SPF_REPORT: Final = (
    "JD-TEXT-cmnytbpww00bjn4d25up0du9a"  # "SPF Surveillance Report #12 — Geylang warehouse"
)


@pytest.fixture
async def seeded_org(settings: Settings, org: org_fixture.Org) -> org_fixture.Org:
    await seeded(settings)
    return org


async def every_item(client: httpx.AsyncClient, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        found = ok(await client.get(SOURCES, params={**params, "page": page, "per_page": 50}))
        items += found["items"]
        if len(items) >= found["total"] or not found["items"]:
            return items
        page += 1


async def stored(settings: Settings, sql: str, **parameters: Any) -> Any:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return await session.scalar(text(sql), parameters)
    finally:
        await database.close()


async def test_cara_pages_every_evidence_item(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the seeded workspace
    cara = client_as("cara")

    # When cara reads the first and the last page of 50
    first = ok(await cara.get(SOURCES, params={"per_page": 50}))
    last = ok(await cara.get(SOURCES, params={"page": 17, "per_page": 50}))

    # Then she pages all 815 items with exactly the contract's fields
    assert list(first) == ["items", "total", "page", "per_page"]
    assert (first["total"], len(first["items"]), first["page"], first["per_page"]) == (
        ALL_EVIDENCE,
        50,
        1,
        50,
    )
    assert all(list(item) == ITEM_KEYS for item in first["items"])
    assert (last["total"], len(last["items"])) == (ALL_EVIDENCE, 15)

    # And every item once, newest first, equal times by id
    items = await every_item(cara)
    ids = [item["id"] for item in items]
    assert (len(ids), len(set(ids))) == (ALL_EVIDENCE, ALL_EVIDENCE)
    occurred = [item["occurred_at"] for item in items]
    assert occurred == list(reversed(await db_order(settings, occurred)))
    for run in runs(items, lambda item: item["occurred_at"]):
        same = [item["id"] for item in run]
        assert same == await db_order(settings, same), same


async def test_ana_lists_only_her_sources_evidence(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When ana pages the sources
    items = await every_item(client_as("ana"))

    # Then she lists only the evidence of CNB Surveillance and SPF
    assert len(items) == ANA_EVIDENCE
    assert {item["source_label"] for item in items} == {"CNB Surveillance", "SPF"}


CONTENT_RANKED: Final = (
    "SELECT id FROM evidence WHERE to_tsvector('english', content) "
    "@@ websearch_to_tsquery('english', :q) "
    "ORDER BY ts_rank(to_tsvector('english', content), "
    "websearch_to_tsquery('english', :q)) DESC, id"
)
TITLE_HITS: Final = (
    "SELECT id FROM evidence "
    "WHERE strpos(lower(CAST(payload_json AS jsonb)->>'title'), lower(:q)) > 0"
)


async def stored_ids(settings: Settings, sql: str, **parameters: Any) -> list[str]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return list(await session.scalars(text(sql), parameters))
    finally:
        await database.close()


def ids_of(items: list[dict[str, Any]]) -> list[str]:
    return [item["id"] for item in items]


def readable_to_ana(items: list[dict[str, Any]]) -> list[str]:
    return [item["id"] for item in items if item["source_label"] in ANA_LABELS]


async def test_q_matches_titles_first_then_content_by_rank(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the content matches for "Somchai" in rank order, and the items whose title holds it
    ranked = await stored_ids(settings, CONTENT_RANKED, q="Somchai")
    titled = set(await stored_ids(settings, TITLE_HITS, q="Somchai"))
    union = titled | set(ranked)
    assert titled, "no title holds Somchai"
    assert set(ranked) - titled, "no content-only match for Somchai"

    # When cara and ana search the sources
    page = ok(await client_as("cara").get(SOURCES, params={"q": "Somchai", "per_page": 50}))
    caras = await every_item(client_as("cara"), q="Somchai")
    anas = await every_item(client_as("ana"), q="Somchai")

    # Then cara's total and items are the union of both sets
    assert page["total"] == len(union)
    ids = ids_of(caras)
    assert (len(ids), set(ids)) == (len(union), union)

    # And every title hit comes before every other item, which keep the content-rank order
    hits = [item_id in titled for item_id in ids]
    assert hits == sorted(hits, reverse=True)
    others = [item_id for item_id in ids if item_id not in titled]
    assert others == [item_id for item_id in ranked if item_id not in titled]

    # And ana's result is cara's less what she can't read
    assert ids_of(anas) == readable_to_ana(caras)


async def spf_report_title(client_as: Clients) -> str:
    return ok(await client_as("cara").get(f"{SOURCES}/{SPF_REPORT}"))["title"]


async def test_q_finds_a_document_by_its_title(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the SPF report's title, which its content does not match as a full-text query
    title = await spf_report_title(client_as)
    content_hit = await stored(
        settings,
        "SELECT to_tsvector('english', content) @@ websearch_to_tsquery('english', :q) "
        "FROM evidence WHERE id = :id",
        q=title,
        id=SPF_REPORT,
    )
    assert content_hit is False

    # When cara searches the exact title
    exact = ok(await client_as("cara").get(SOURCES, params={"q": title}))

    # Then the report is the first item
    assert exact["items"][0]["id"] == SPF_REPORT

    # And a differently cased part of the title lists it on page 1, before every other title
    found = ok(
        await client_as("cara").get(SOURCES, params={"q": "geylang WAREHOUSE", "per_page": 50})
    )
    ids = ids_of(found["items"])
    assert SPF_REPORT in ids
    position = ids.index(SPF_REPORT)
    lacking = [
        index
        for index, item in enumerate(found["items"])
        if "geylang warehouse" not in item["title"].lower()
    ]
    assert all(position < index for index in lacking)


async def test_title_search_lists_only_readable_documents(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the SPF report's exact title
    title = await spf_report_title(client_as)

    # When cara and ana search it
    caras_page = ok(await client_as("cara").get(SOURCES, params={"q": title}))
    anas_page = ok(await client_as("ana").get(SOURCES, params={"q": title}))
    caras = await every_item(client_as("cara"), q=title)
    anas = await every_item(client_as("ana"), q=title)

    # Then cara finds the report on page 1
    assert SPF_REPORT in ids_of(caras_page["items"])

    # And ana, who does not read its source, gets none of it and cara's result less the rest
    assert SPF_REPORT not in ids_of(anas)
    assert anas_page["total"] == len(readable_to_ana(caras))
    assert ids_of(anas) == readable_to_ana(caras)


async def test_title_search_reads_the_query_as_plain_text(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given every item cara reads
    everything = await every_item(client_as("cara"))
    for q in ("%", "_"):
        # When cara searches a LIKE wildcard
        found = await every_item(client_as("cara"), q=q)

        # Then she gets the titles holding it literally, and the content matches
        literal = {item["id"] for item in everything if q in item["title"]}
        content = set(await stored_ids(settings, CONTENT_RANKED, q=q))
        assert set(ids_of(found)) == literal | content, q
        assert len(found) < len(everything), q


async def test_a_source_document_shows_its_content_metadata_and_label(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When cara opens Tan's own seed record
    document = ok(await client_as("cara").get(f"{SOURCES}/JD-{TAN}"))

    # Then it carries exactly the contract's fields, its label and its stored content
    assert list(document) == DOCUMENT_KEYS
    assert document["id"] == f"JD-{TAN}"
    assert document["source_label"] == "Ontograph seed"
    assert document["entity_ids"] == [TAN]
    content = await stored(settings, "SELECT content FROM evidence WHERE id = :id", id=f"JD-{TAN}")
    assert document["content"] == content


async def test_hidden_and_unknown_evidence_answer_alike(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the export's own record, which ana can't read, and an id nobody has
    ana = client_as("ana")

    # When ana opens both
    hidden = await ana.get(f"{SOURCES}/JD-SNAPSHOT")
    unknown = await ana.get(f"{SOURCES}/JD-unknown")

    # Then both answers are the same 404
    assert (hidden.status_code, hidden.json()) == (404, EVIDENCE_NOT_FOUND)
    assert (hidden.status_code, hidden.content) == (unknown.status_code, unknown.content)

    # And cara opens the export's record
    assert (await client_as("cara").get(f"{SOURCES}/JD-SNAPSHOT")).status_code == 200


async def test_an_id_holding_a_nul_character_answers_like_an_unknown_one(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    ana = client_as("ana")
    # Given the answer for an id nobody has
    unknown = await ana.get(f"{SOURCES}/JD-unknown")
    for evidence_id in ("a%00b", "%00", "JD-SNAPSHOT%00"):
        # When ana opens a source id holding a NUL character
        response = await ana.get(f"{SOURCES}/{evidence_id}")

        # Then the answer is the unknown id's 404
        assert (response.status_code, response.json()) == (404, EVIDENCE_NOT_FOUND), evidence_id
        assert response.content == unknown.content, evidence_id


async def test_entity_ids_name_only_visible_objects(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When ana and cara open the edge row naming Tan and a case only cara sees
    anas = ok(await client_as("ana").get(f"{SOURCES}/{SUSPECT_EDGE}"))
    caras = ok(await client_as("cara").get(f"{SOURCES}/{SUSPECT_EDGE}"))

    # Then ana's entity ids leave out the case
    assert anas["entity_ids"] == [TAN]
    assert caras["entity_ids"] == [TAN, SUSPECT_CASE]
    assert anas["source_label"] == "CNB Surveillance"


async def test_the_list_parameters_are_bounded(org: org_fixture.Org, client_as: Clients) -> None:
    for params in ({"page": 0}, {"per_page": 51}, {"per_page": 0}, {"q": "x" * 201}):
        # When cara asks outside the bounds
        response = await client_as("cara").get(SOURCES, params=params)

        # Then FastAPI refuses the query
        assert response.status_code == 422, (params, response.text)


async def test_a_q_holding_a_nul_character_is_422(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    for q in ("\x00", "x\x00y"):
        # When cara lists the sources matching text holding a NUL character
        response = await client_as("cara").get(SOURCES, params={"q": q})

        # Then FastAPI refuses the query before it reaches the database
        assert response.status_code == 422, (q, response.text)


async def test_sources_need_a_member(org: org_fixture.Org, client_as: Clients) -> None:
    # Then no token is 401, and zoe (no Team) gets the D6 sentence, for the list and an item
    await needs_a_member(client_as, "GET", SOURCES)
    await needs_a_member(client_as, "GET", f"{SOURCES}/JD-SNAPSHOT")
