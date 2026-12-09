from collections.abc import Callable
from typing import Any, Final

import httpx
import org_fixture
import pytest
from copilot_support import FIRST_CASE, SOMCHAI, TAN, TOO_LARGE, detail_view, graph_view
from entities_support import ANAS_PHONE, needs_a_member, ok, seed
from seed_support import seeded

from harbor.assistant.suggestions import build_suggestions
from harbor.assistant.ui_actions import ACTIONS, available_actions
from harbor.auth import Member
from harbor.config import Settings
from harbor.ontology_contracts import NAME_KEY
from harbor.org_rules import TeamNode
from harbor.view_context import ResolvedObject, ResolvedView
from harbor.view_contracts import ViewContext

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
SUGGESTIONS: Final = "/api/assistant/suggestions"
PAGE_TEMPLATES: Final = {
    "dashboard": (
        "What entities exist?",
        "Show recent activity",
        "Summarize the most critical recent alerts",
    ),
    "data": (
        "What data has been ingested?",
        "Summarize the status of the latest sync",
        "Search for an entity",
    ),
    "entities.list": (
        "Search for an entity",
        "Show the most connected people",
        "Explore connections",
    ),
    "review": ("Search for an entity", "Explore connections", "Show graph overview"),
    "admin.org": ("Search for an entity", "Explore connections", "Show graph overview"),
    "settings.ai": ("Search for an entity", "Explore connections", "Show graph overview"),
}
TEAM: Final = TeamNode("T0001", None, "Root", "Global", "Global", "read_approve")
CARA: Final = Member(
    id="cara", display_name="Cara", team=TEAM, is_admin=False, readable=frozenset()
)


def chip(text: str) -> dict[str, Any]:
    return {"label": text, "action": "ask", "params": {"question": text}}


@pytest.fixture
async def seeded_org(settings: Settings, org: org_fixture.Org) -> org_fixture.Org:
    await seeded(settings)
    return org


async def suggestions(client: httpx.AsyncClient, view: dict[str, Any]) -> list[dict[str, Any]]:
    return ok(await client.post(SUGGESTIONS, json={"view": view}))["items"]


def seeded_name(object_id: str) -> str:
    ontology = seed().workspace.ontology
    if ontology is None:
        raise RuntimeError("The seed has no ontology")
    return next(
        str(a.value)
        for a in ontology.assertions
        if a.object_id == object_id and a.property_name == NAME_KEY
    )


async def test_two_selected_on_the_graph_offer_the_path_chip_then_the_graph_templates(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given cara on the graph with Tan and Somchai selected
    # When she asks for suggestions
    items = await suggestions(client_as("cara"), graph_view(TAN, SOMCHAI))

    # Then the path chip comes first, then the graph page's three templates
    assert items == [
        {
            "label": "Find shortest path between Tan Wei Ming and Somchai Rattanakorn",
            "action": "graph_find_path",
            "params": {"from_id": TAN, "to_id": SOMCHAI},
        },
        chip("Identify key clusters in the visible network"),
        chip("Find the central hub node"),
        chip("Who has the most connections?"),
    ]


async def test_an_entity_detail_view_fills_the_person_templates_with_the_name(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given cara on Tan's page
    # When she asks for suggestions
    items = await suggestions(client_as("cara"), detail_view(TAN))

    # Then the graph chip comes first, then the person templates named for Tan
    assert items == [
        {
            "label": "Show Tan Wei Ming on the graph",
            "action": "open_graph",
            "params": {"object_ids": [TAN]},
        },
        chip("Show all connections for Tan Wei Ming"),
        chip("Which organizations is Tan Wei Ming linked to?"),
        chip("What transactions involve Tan Wei Ming?"),
    ]


@pytest.mark.parametrize("view_kind", PAGE_TEMPLATES)
async def test_each_view_kind_uses_its_page_templates(
    seeded_org: org_fixture.Org, client_as: Clients, view_kind: str
) -> None:
    # Given cara on a view without objects
    # When she asks for suggestions
    items = await suggestions(client_as("cara"), {"view": view_kind, "title": "Page"})

    # Then she gets the three templates of that view's page
    assert items == [chip(text) for text in PAGE_TEMPLATES[view_kind]]


async def test_a_hidden_focus_answers_byte_for_byte_like_an_unknown_one(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given ana, who cannot see FIRST_CASE
    ana = client_as("ana")

    # When she asks for suggestions on its page and on the page of an id that never existed
    hidden = await ana.post(SUGGESTIONS, json={"view": detail_view(FIRST_CASE)})
    unknown = await ana.post(SUGGESTIONS, json={"view": detail_view("OBJ-X")})

    # Then both answers are the same bytes, naming neither the id nor its name
    assert hidden.status_code == unknown.status_code == 200, hidden.text
    assert hidden.content == unknown.content
    assert FIRST_CASE not in hidden.text
    assert seeded_name(FIRST_CASE) not in hidden.text


VIEWS: Final = (
    graph_view(TAN, SOMCHAI),
    graph_view(TAN),
    graph_view(TAN, SOMCHAI, FIRST_CASE),
    detail_view(TAN, SOMCHAI),
    detail_view(ANAS_PHONE),
    {"view": "entities.list", "selection_ids": [TAN, SOMCHAI, FIRST_CASE]},
    {"view": "entities.compare", "selection_ids": [TAN, FIRST_CASE]},
    {"view": "dashboard"},
    {"view": "admin.users", "focus_id": TAN},
    {"view": "sources.detail", "focus_id": FIRST_CASE},
)


@pytest.mark.parametrize("staff_id", ["cara", "ana"])
async def test_chips_never_exceed_four_and_each_is_an_available_action_with_valid_params(
    seeded_org: org_fixture.Org, client_as: Clients, staff_id: str
) -> None:
    for view in VIEWS:
        # Given a reader on one of several views
        # When they ask for suggestions
        items = await suggestions(client_as(staff_id), view)

        # Then there are at most four, each available there, with params its action accepts
        assert 1 <= len(items) <= 4, (view, items)
        offered = available_actions(ViewContext.model_validate(view).view, CARA)
        for item in items:
            assert item["action"] in offered, (view, item)
            assert 1 <= len(item["label"]) <= 80
            ACTIONS[item["action"]].params.model_validate(item["params"])


async def test_suggestions_need_no_model(settings: Settings, client_as: Clients) -> None:
    # Given the default test settings: Organisation AI off and no provider
    await seeded(settings)

    # When cara asks for suggestions
    response = await client_as("cara").post(SUGGESTIONS, json={"view": detail_view(TAN)})

    # Then they are given
    assert response.status_code == 200, response.text
    assert len(response.json()["items"]) == 4


async def test_suggestions_refuse_a_client_action_list_and_an_oversized_view(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    cara = client_as("cara")
    # Given a view carrying its own action list
    listed = graph_view(TAN) | {"available_actions": ["propose_link"]}

    # Then it is refused as an extra field of the view
    refused = await cara.post(SUGGESTIONS, json={"view": listed})
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"][0]
    assert detail["type"] == "extra_forbidden"
    assert detail["loc"] == ["body", "view", "available_actions"]

    # And a view over 16 KiB is too large
    links = [f"L{i:059d}" for i in range(300)]
    oversized = graph_view(TAN) | {"graph": {"node_ids": [TAN], "link_ids": links}}
    too_large = await cara.post(SUGGESTIONS, json={"view": oversized})
    assert (too_large.status_code, too_large.json()) == (422, TOO_LARGE)


async def test_suggestions_follow_d6(seeded_org: org_fixture.Org, client_as: Clients) -> None:
    # Given no token, and zoe, who has no Team
    # Then the route answers the D6 sentences
    await needs_a_member(client_as, "POST", SUGGESTIONS, {"view": detail_view(TAN)})


async def test_suggestions_are_deterministic(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given cara on the graph
    cara = client_as("cara")

    # When she asks twice
    first = await cara.post(SUGGESTIONS, json={"view": graph_view(TAN, SOMCHAI)})
    second = await cara.post(SUGGESTIONS, json={"view": graph_view(TAN, SOMCHAI)})

    # Then the answers are the same bytes
    assert first.status_code == 200, first.text
    assert first.content == second.content


def test_long_names_are_cut_to_eighty_characters() -> None:
    # Given a resolved entity page whose subject has a 100-character name
    name = "N" * 100
    view = ViewContext(view="entities.detail", focus_id="P1", object_ids=("P1",))
    resolved = ResolvedView(
        view=view,
        objects=(ResolvedObject("P1", "person", name),),
        links=(),
        object_types=frozenset({"person"}),
        link_types=frozenset(),
        available_actions=available_actions("entities.detail", CARA),
        can_propose=True,
    )

    # When the chips are built
    items = build_suggestions(resolved)

    # Then every label is at most 80 characters, cut with an ellipsis, and questions are whole
    assert len(items) == 4
    assert all(len(item.label) <= 80 for item in items)
    assert all(item.label.endswith("…") and len(item.label) == 80 for item in items)
    assert items[1].params == {"question": f"Show all connections for {name}"}
    assert items[0].params == {"object_ids": ["P1"]}
