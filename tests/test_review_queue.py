"""Task 14: GET /api/review/queue lists pending proposals and who may approve them."""

from collections.abc import Callable
from typing import Any, Final

import httpx
import org_fixture
import pytest
from qa_graph import load_qa_graph
from test_approval_paths import (
    HIGHER,
    INTEL_LABEL,
    NO_TEAM,
    NOT_SET_UP,
    PROPOSED,
    ok,
    propose,
    propose_type_change,
    refused,
    update_user,
    write,
)
from test_approval_truth_table import ALLOWED, PROPOSERS, USERS

from harbor import org_store
from harbor.config import Settings

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
QUEUE: Final = "/api/review/queue"
LINK: Final = {"link_type": "employed_by", "source": "P2", "target": "O1"}


async def queue(client: httpx.AsyncClient, tab: str = "awaiting", **params: Any) -> dict[str, Any]:
    return ok(await client.get(QUEUE, params={"tab": tab, **params}))


def ids(page: dict[str, Any]) -> list[str]:
    return [item["id"] for item in page["items"]]


async def test_bens_awaiting_tab_lists_anas_proposal_and_not_vics(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's and vic's pending task proposals
    await load_qa_graph(settings)
    anas = await propose(client_as("ana"))
    await propose(client_as("vic"), title="Check the bank records")

    # When ben reads the awaiting tab
    page = await queue(client_as("ben"))

    # Then it lists ana's proposal, which he may approve, and not vic's
    assert ids(page) == [anas["id"]]
    assert page["tab"] == "awaiting"


async def test_an_item_carries_kind_title_proposer_label_and_created_at(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's pending link proposal
    await load_qa_graph(settings)
    proposal = await propose(
        client_as("ana"),
        "create_link",
        title="Ben Tan works for Northwind Trading",
        parameters=LINK,
    )

    # When ben reads the awaiting tab
    page = await queue(client_as("ben"))

    # Then the item is exactly what the queue contract names
    assert page == {
        "tab": "awaiting",
        "items": [
            {
                "kind": "proposal",
                "id": proposal["id"],
                "title": "Ben Tan works for Northwind Trading",
                "proposer": {"staff_id": "ana", "team_label": INTEL_LABEL},
                "created_at": proposal["proposed_at"],
                "can_approve": True,
                "reason": None,
            }
        ],
        "next_offset": None,
    }


async def test_awaiting_lists_only_items_the_reader_can_approve(
    settings: Settings, client_as: Clients
) -> None:
    # Given one pending task proposal per D16 proposer
    await load_qa_graph(settings)
    proposed = {
        proposer: (await propose(client_as(proposer), title=f"Check {proposer}'s manifest"))["id"]
        for proposer in PROPOSERS
    }

    # When each D16 user with an active Team reads the awaiting tab
    for reader, (team, active) in USERS.items():
        if team is None or not active:
            continue
        page = await queue(client_as(reader))

        # Then it lists exactly the proposals the D16 table lets them approve
        expected = {proposed[p] for p, approver, _ in ALLOWED if approver == reader}
        assert set(ids(page)) == expected, reader
        assert all(item["can_approve"] and item["reason"] is None for item in page["items"])

    # And the read-only members ana and vic have nothing to approve
    assert ids(await queue(client_as("ana"))) == []
    assert ids(await queue(client_as("vic"))) == []


async def test_mine_lists_the_readers_pending_proposals_with_the_self_reason(
    settings: Settings, client_as: Clients
) -> None:
    # Given two pending proposals by ana and one by ben
    await load_qa_graph(settings)
    ana = client_as("ana")
    first = await propose(ana)
    second = await propose(ana, title="Check the second manifest")
    await propose(client_as("ben"), title="Check the bank records")

    # When ana reads her own tab
    page = await queue(ana, "mine")

    # Then it lists her proposals, each with the self-approval reason
    assert set(ids(page)) == {first["id"], second["id"]}
    for item in page["items"]:
        assert (item["can_approve"], item["reason"]) == (False, PROPOSED)


async def test_all_lists_what_the_reader_may_see_with_each_reason(
    settings: Settings, client_as: Clients
) -> None:
    # Given gil's task proposal, ana's link between records vic can't read, and vic's own
    await load_qa_graph(settings)
    gils = await propose(client_as("gil"))
    anas = await propose(
        client_as("ana"), "create_link", title="Ben Tan at Northwind", parameters=LINK
    )
    vics = await propose(client_as("vic"), title="Check the bank records")

    # When hal reads every tab item
    items = {item["id"]: item for item in (await queue(client_as("hal"), "all"))["items"]}

    # Then gil's carries why hal can't approve it, and ana's says he can
    assert (items[gils["id"]]["can_approve"], items[gils["id"]]["reason"]) == (False, HIGHER)
    assert (items[anas["id"]]["can_approve"], items[anas["id"]]["reason"]) == (True, None)

    # And vic sees her own proposal but not ana's, whose records she can't read
    seen = ids(await queue(client_as("vic"), "all"))
    assert vics["id"] in seen
    assert anas["id"] not in seen


async def test_decided_proposals_leave_the_queue(settings: Settings, client_as: Clients) -> None:
    # Given ana's pending proposal
    await load_qa_graph(settings)
    proposal = await propose(client_as("ana"))

    # When ben approves it
    ok(
        await client_as("ben").post(
            f"/api/proposals/{proposal['id']}/review", json={"decision": "approved"}
        )
    )

    # Then it is in no tab of anyone
    for reader in ("ana", "ben", "cara"):
        for tab in ("awaiting", "mine", "all"):
            assert proposal["id"] not in ids(await queue(client_as(reader), tab)), (reader, tab)


async def test_a_type_change_is_listed_as_a_type_change(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's pending type change
    await load_qa_graph(settings)
    proposal = await propose_type_change(client_as("ana"))

    # When ben reads the awaiting tab
    [item] = (await queue(client_as("ben")))["items"]

    # Then the item is a type change
    assert (item["id"], item["kind"]) == (proposal["id"], "type_change")


async def test_the_queue_orders_newest_first_and_pages(
    settings: Settings, client_as: Clients
) -> None:
    # Given five pending proposals by ana
    await load_qa_graph(settings)
    made = [await propose(client_as("ana"), title=f"Check manifest {n}") for n in range(5)]
    by_id = sorted(made, key=lambda p: p["id"])
    newest_first = [p["id"] for p in sorted(by_id, key=lambda p: p["proposed_at"], reverse=True)]

    # When ben pages through the awaiting tab two at a time
    pages = []
    offset: int | None = 0
    while offset is not None:
        page = await queue(client_as("ben"), limit=2, offset=offset)
        pages.append(page)
        offset = page["next_offset"]

    # Then the items come newest first, and each page names where the next one starts
    assert [p["next_offset"] for p in pages] == [2, 4, None]
    assert [i for p in pages for i in ids(p)] == newest_first


async def test_a_removed_proposer_team_is_labelled_removed(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's pending proposal
    await load_qa_graph(settings)
    proposal = await propose(client_as("ana"))

    # When ana moves to T0004 and T0003, where only the inactive ida stays, is removed
    await write(settings, lambda s: update_user(s, "ana", team_id="T0004"))

    async def remove(session: Any) -> None:
        record = await org_store.team_record(session, "T0003")
        assert record is not None
        await org_store.remove_team(
            session, org_fixture.ACTOR, "T0003", expected_version=record.version
        )

    await write(settings, remove)

    # Then the item names the removed Team
    [item] = [i for i in (await queue(client_as("gil")))["items"] if i["id"] == proposal["id"]]
    assert item["proposer"]["team_label"] == f"{INTEL_LABEL} (removed)"

    # And only the fallback rule applies: ben may no longer approve it, gil still may
    assert proposal["id"] not in ids(await queue(client_as("ben")))
    assert item["can_approve"] is True


async def test_users_without_an_active_team_are_refused(
    settings: Settings, client_as: Clients
) -> None:
    # When zoe, without a Team, and ida, inactive, read the queue
    # Then both are refused
    refused(await client_as("zoe").get(QUEUE), 403, NO_TEAM)
    refused(await client_as("ida").get(QUEUE), 403, NOT_SET_UP)


async def test_an_unknown_tab_is_422(settings: Settings, client_as: Clients) -> None:
    # When ben asks for a tab the queue doesn't have
    response = await client_as("ben").get(QUEUE, params={"tab": "later"})

    # Then the request is refused as invalid
    assert response.status_code == 422, response.text
