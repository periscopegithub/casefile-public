"""Task 18: GET /api/objects/{id}/timeline lists an object's readable links, newest first."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from entities_support import (
    ANA_TAN_TIMELINE,
    ANAS_PHONE,
    CARA_TAN_LINKS,
    FIRST_CASE,
    JADE_CONSTRUCTION,
    OBJECT_NOT_FOUND,
    SENT_BY_TAN,
    TAN,
    TAN_SOMCHAI_TEXT,
    needs_a_member,
    ok,
    runs,
)
from seed_support import seeded

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import LinkRecord
from harbor.ontology_writes import Cause, add_links

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]


@pytest.fixture
async def seeded_org(settings: Settings, org: org_fixture.Org) -> org_fixture.Org:
    await seeded(settings)
    return org


async def timeline(client: httpx.AsyncClient, object_id: str) -> dict[str, Any]:
    return ok(await client.get(f"/api/objects/{object_id}/timeline"))


async def test_cara_reads_tans_links_newest_first(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When cara reads Tan's timeline
    result = await timeline(client_as("cara"), TAN)

    # Then it lists all his links, newest first, equal dates by link id
    items = result["items"]
    assert (len(items), result["truncated"]) == (CARA_TAN_LINKS, False)
    dated = [item["date"] for item in items if item["date"] is not None]
    assert dated == sorted(dated, reverse=True)
    assert [item["date"] for item in items[len(dated) :]] == [None] * (len(items) - len(dated))
    for run in runs(items, lambda item: item["date"]):
        ids = [item["link_id"] for item in run]
        assert ids == sorted(ids), ids

    # And the newest is the SPF association with Jade Construction
    assert items[0] == {
        "link_id": "cmnytbpyh00i7n4d24bh6ilpp",
        "type_id": "associated_with",
        "label": "ASSOCIATED_WITH",
        "direction": "undirected",
        "other": {
            "id": JADE_CONSTRUCTION,
            "type_id": "organization",
            "name": "Jade Construction Pte Ltd",
        },
        "date": "2025-11-10",
        "source_label": "SPF",
    }


async def test_direction_follows_the_link_type(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the Text that was SENT_BY Tan
    cara = client_as("cara")

    # When cara reads Tan's and the Text's timelines
    tans = {item["link_id"]: item for item in (await timeline(cara, TAN))["items"]}
    texts = {item["link_id"]: item for item in (await timeline(cara, TAN_SOMCHAI_TEXT))["items"]}

    # Then the directional link is incoming to Tan and outgoing from the Text
    assert (tans[SENT_BY_TAN]["direction"], tans[SENT_BY_TAN]["label"]) == ("incoming", "SENT_BY")
    assert texts[SENT_BY_TAN]["direction"] == "outgoing"
    assert tans[SENT_BY_TAN]["other"]["id"] == TAN_SOMCHAI_TEXT
    assert texts[SENT_BY_TAN]["other"]["id"] == TAN

    # And an undirected type is undirected whichever end reads it
    belongs = [item for item in tans.values() if item["type_id"] == "belongs_to"]
    assert belongs
    assert {item["direction"] for item in belongs} == {"undirected"}


async def test_ana_reads_only_readable_links_with_visible_ends(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When ana reads Tan's timeline
    result = await timeline(client_as("ana"), TAN)

    # Then it holds only the links she reads whose far end she sees
    assert [(i["link_id"], i["type_id"], i["date"]) for i in result["items"]] == list(
        ANA_TAN_TIMELINE
    )
    assert result["truncated"] is False


async def test_a_link_without_a_source_date_takes_its_first_history_date(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given a new USES link from Tan to a phone ana sees, without a source date
    before = datetime.now(UTC).date().isoformat()
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await add_links(
                session,
                [
                    LinkRecord(
                        id="T18-L",
                        type_id="uses",
                        source_id=TAN,
                        target_id=ANAS_PHONE,
                        data_source_id="seed-cnb-surveillance",
                        metadata={},
                    )
                ],
                Cause("test", "test", "task-18", "seed-cnb-surveillance"),
            )
    finally:
        await database.close()

    for reader in ("cara", "ana"):
        # When each reader reads Tan's timeline
        items = (await timeline(client_as(reader), TAN))["items"]
        after = datetime.now(UTC).date().isoformat()

        # Then the new link comes first, dated by its first history row
        assert items[0]["link_id"] == "T18-L", reader
        assert items[0]["date"] in {before, after}, (reader, items[0])
        assert items[0]["other"]["id"] == ANAS_PHONE, reader


async def test_a_hidden_object_answers_like_an_unknown_one(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given a case ana can't see, and an id nobody has
    ana = client_as("ana")

    # When ana reads both timelines
    hidden = await ana.get(f"/api/objects/{FIRST_CASE}/timeline")
    unknown = await ana.get(f"/api/objects/{uuid4()}/timeline")

    # Then both answers are the same 404
    assert (hidden.status_code, hidden.json()) == (404, OBJECT_NOT_FOUND)
    assert (hidden.status_code, hidden.content) == (unknown.status_code, unknown.content)


async def test_an_id_holding_a_nul_character_answers_like_an_unknown_one(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    ana = client_as("ana")
    # Given the answer for an id nobody has
    unknown = await ana.get(f"/api/objects/{uuid4()}/timeline")
    for object_id in ("a%00b", "%00", f"{TAN}%00"):
        # When ana reads the timeline of an id holding a NUL character
        response = await ana.get(f"/api/objects/{object_id}/timeline")

        # Then the answer is the unknown id's 404
        assert (response.status_code, response.json()) == (404, OBJECT_NOT_FOUND), object_id
        assert response.content == unknown.content, object_id


async def test_the_timeline_needs_a_member(org: org_fixture.Org, client_as: Clients) -> None:
    # Then no token is 401, and zoe (no Team) gets the D6 sentence
    await needs_a_member(client_as, "GET", f"/api/objects/{TAN}/timeline")
