"""Task 18: GET /api/dashboard/kpis counts readable objects and links, and the reader's queue."""

from collections.abc import Callable
from typing import Final

import httpx
import org_fixture
import pytest
from entities_support import ANA_KPIS, ANA_LINKS, CARA_KPIS, CARA_LINKS, needs_a_member, ok
from qa_graph import load_qa_graph
from seed_support import seeded
from test_approval_paths import propose

from harbor.config import Settings

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
KPIS: Final = "/api/dashboard/kpis"


@pytest.fixture
async def seeded_org(settings: Settings, org: org_fixture.Org) -> org_fixture.Org:
    await seeded(settings)
    return org


def counts(rows: tuple[tuple[str, str, int], ...]) -> list[dict[str, object]]:
    return [{"type_id": t, "label": label, "count": n} for t, label, n in rows]


async def test_cara_counts_every_seeded_type_in_presentation_order(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When cara reads the KPIs
    kpis = ok(await client_as("cara").get(KPIS))

    # Then every type is counted in presentation order, and every link
    assert list(kpis) == ["types", "links", "awaiting_my_approval"]
    assert kpis["types"] == counts(CARA_KPIS)
    assert kpis["links"] == CARA_LINKS


async def test_anas_kpis_count_only_readable_name_objects_and_readable_links(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # When ana reads the KPIs
    kpis = ok(await client_as("ana").get(KPIS))

    # Then every type is listed, counting only the objects she can name and the links she reads
    assert kpis["types"] == counts(ANA_KPIS)
    assert kpis["links"] == ANA_LINKS


async def test_awaiting_my_approval_equals_the_review_queue(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's pending proposal
    await load_qa_graph(settings)
    await propose(client_as("ana"))

    for staff_id, expected in (("ben", 1), ("vic", 0), ("ana", 0), ("cara", None)):
        # When each reader reads the KPIs and the awaiting tab
        kpis = ok(await client_as(staff_id).get(KPIS))
        queue = ok(
            await client_as(staff_id).get(
                "/api/review/queue", params={"tab": "awaiting", "limit": 100}
            )
        )

        # Then the awaiting count is the queue's
        assert kpis["awaiting_my_approval"] == len(queue["items"]), staff_id
        if expected is not None:
            assert kpis["awaiting_my_approval"] == expected, staff_id


async def test_an_empty_database_has_no_types_and_no_links(
    org: org_fixture.Org, client_as: Clients
) -> None:
    # When cara reads the KPIs of an empty workspace
    kpis = ok(await client_as("cara").get(KPIS))

    # Then there is nothing to count
    assert kpis == {"types": [], "links": 0, "awaiting_my_approval": 0}


async def test_the_kpis_need_a_member(org: org_fixture.Org, client_as: Clients) -> None:
    # Then no token is 401, and zoe (no Team) gets the D6 sentence
    await needs_a_member(client_as, "GET", KPIS)
