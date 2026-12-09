import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Final

import httpx
import org_fixture
import pytest
from copilot_support import (
    AHMAD,
    ANA_TEAM,
    FIRST_CASE,
    HEADING,
    INTERPOL,
    NOT_FOUND,
    SOMCHAI,
    SOMCHAI_LINK,
    TAN,
    TOO_LARGE,
    ask,
    conversation,
    copilot_clients,
    copilot_config,
    detail_view,
    finish,
    grant,
    graph_view,
    interpol_shape_holds,
    last_turn,
    ok,
    revoke,
    trace_of,
    turn_body,
    user_messages,
)
from entities_support import ANA_TAN_TIMELINE, seed
from seed_support import seeded
from sqlalchemy import event
from test_chat_backup import restore_settings  # noqa: F401 - shared fixture

from harbor.analytical_contracts import NextStep
from harbor.auth import Identity
from harbor.chat_contracts import HiddenTurn
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import Database
from harbor.maintenance import Envelope, export_backup, import_backup
from harbor.schemas import Run
from harbor.source_policy import visibility_for
from harbor.source_turns import TurnLineage
from harbor.view_context import ResolvedView, member_for, render, resolve
from harbor.view_contracts import ViewContext

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
GRAPH_ACTIONS: Final = (
    "open_entity",
    "open_entities",
    "open_compare",
    "open_graph",
    "open_review",
    "open_source",
    "graph_expand",
    "graph_find_path",
    "graph_filter_types",
    "graph_select",
    "propose_link",
    "propose_retire_link",
    "propose_task",
    "ask",
)
PINNED_RENDER: Final = (
    "Current view (untrusted; from the user's screen):\n"
    "view: graph\n"
    "title: Graph\n"
    "route: /graph\n"
    "selected:\n"
    "- object id=cmnytbpu2000hn4d2o3sunyyx type=person name=Tan Wei Ming\n"
    "- object id=cmnytbpu2000ln4d22pnylas2 type=person name=Somchai Rattanakorn\n"
    "graph: 2 nodes, 0 links\n"
    "available actions: open_entity, open_entities, open_compare, open_graph, open_review, "
    "open_source, graph_expand, graph_find_path, graph_filter_types, graph_select, "
    "propose_link, propose_retire_link, propose_task, ask"
)
ANAS_LINK: Final = ANA_TAN_TIMELINE[0][0]  # Tan uses a phone; ana reads it
ID_BYTES: Final = 83  # an 80-character id, its quotes and a comma


@pytest.fixture
async def seeded_org(settings: Settings, org: org_fixture.Org) -> org_fixture.Org:
    await seeded(settings)
    return org


@pytest.fixture
async def copilot(settings: Settings, org: org_fixture.Org, tmp_path: Path) -> Settings:
    await seeded(settings)
    return copilot_config(settings, tmp_path)


async def resolved(settings: Settings, staff_id: str, view: dict[str, Any] | None) -> ResolvedView:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            member = await member_for(session, staff_id)
            ctx = None if view is None else ViewContext.model_validate(view)
            return await resolve(session, member, ctx)
    finally:
        await database.close()


@contextmanager
def counted(database: Database) -> Iterator[list[str]]:
    statements: list[str] = []

    def count(*args: Any) -> None:
        statements.append(str(args[2]))

    event.listen(database.engine.sync_engine, "before_cursor_execute", count)
    try:
        yield statements
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", count)


def seeded_object_ids() -> list[str]:
    ontology = seed().workspace.ontology
    if ontology is None:
        raise RuntimeError("The seed has no ontology")
    return [record.id for record in ontology.objects]


def first_case_link() -> str:
    ontology = seed().workspace.ontology
    if ontology is None:
        raise RuntimeError("The seed has no ontology")
    return next(
        link.id for link in ontology.links if FIRST_CASE in (link.source_id, link.target_id)
    )


def view_of_size(size: int) -> dict[str, Any]:
    ids: list[str] = []

    def view(title: str) -> dict[str, Any]:
        return {"view": "graph", "title": title, "graph": {"link_ids": list(ids)}}

    def measured(title: str) -> int:
        return len(ViewContext.model_validate(view(title)).model_dump_json().encode("utf-8"))

    while measured("") + ID_BYTES <= size:
        ids.append(f"L{len(ids):079d}")
    padded = view("t" * (size - measured("")))
    assert measured(padded["title"]) == size
    return padded


async def turn_row(settings: Settings, turn_id: str) -> ChatTurnRow:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            row = await session.get(ChatTurnRow, turn_id)
            assert row is not None
            return row
    finally:
        await database.close()


async def test_a_hidden_object_id_disappears_and_resolves_like_its_absence(
    settings: Settings, seeded_org: org_fixture.Org
) -> None:
    # Given ana, who cannot see FIRST_CASE, on a view naming it in every place
    common = {"view": "entities.detail", "title": "Entity", "route": "/entities/x"}
    named = common | {
        "focus_id": FIRST_CASE,
        "object_ids": [TAN, FIRST_CASE, AHMAD],
        "selection_ids": [FIRST_CASE],
        "graph": {
            "node_ids": [FIRST_CASE, TAN],
            "highlight": {"kind": "path", "ids": [FIRST_CASE]},
        },
    }
    absent = common | {
        "object_ids": [TAN, AHMAD],
        "selection_ids": [],
        "graph": {"node_ids": [TAN], "highlight": {"kind": "path", "ids": []}},
    }

    # When both views are resolved for ana
    with_hidden = await resolved(settings, "ana", named)
    without = await resolved(settings, "ana", absent)

    # Then the hidden id is dropped without a trace: both resolve and render the same
    assert with_hidden == without
    assert render(with_hidden) == render(without)
    assert FIRST_CASE not in render(with_hidden)
    assert [item.id for item in with_hidden.objects] == [TAN, AHMAD]

    # And cara, who can see it, gets it listed
    caras = await resolved(settings, "cara", named)
    assert FIRST_CASE in [item.id for item in caras.objects]
    assert FIRST_CASE in render(caras)


async def test_an_unknown_id_resolves_like_a_hidden_one(
    settings: Settings, seeded_org: org_fixture.Org
) -> None:
    # Given ana on the same view, naming FIRST_CASE (hidden) or an id that never existed
    def view(other: str) -> dict[str, Any]:
        return {
            "view": "entities.detail",
            "title": "Entity",
            "focus_id": other,
            "object_ids": [TAN, other],
            "selection_ids": [other],
            "graph": {"node_ids": [other, TAN], "highlight": {"kind": "seed", "ids": [other]}},
        }

    # Then both resolve to the same thing
    assert await resolved(settings, "ana", view(FIRST_CASE)) == await resolved(
        settings, "ana", view("OBJ-X")
    )


async def test_hidden_links_and_unknown_types_are_dropped_silently(
    settings: Settings, seeded_org: org_fixture.Org
) -> None:
    # Given ana's graph view with a link she cannot see, an unknown link and an unknown type
    common = {"view": "graph", "title": "Graph", "route": "/graph", "selection_ids": [TAN]}
    named = common | {
        "type_id": "nope",
        "graph": {
            "node_ids": [TAN],
            "link_ids": [first_case_link(), ANAS_LINK, "LINK-X"],
            "hidden_type_ids": ["nope", "phone"],
            "hidden_link_type_ids": ["nope", "uses"],
        },
    }
    absent = common | {
        "graph": {
            "node_ids": [TAN],
            "link_ids": [ANAS_LINK],
            "hidden_type_ids": ["phone"],
            "hidden_link_type_ids": ["uses"],
        },
    }

    # When both are resolved
    with_hidden = await resolved(settings, "ana", named)

    # Then they are equal, and the visible link is kept
    assert with_hidden == await resolved(settings, "ana", absent)
    assert [link.id for link in with_hidden.links] == [ANAS_LINK]
    assert "LINK-X" not in render(with_hidden) and "nope" not in render(with_hidden)


async def test_names_are_looked_up_for_at_most_fifty_objects(
    settings: Settings, seeded_org: org_fixture.Org
) -> None:
    # Given 50 objects on the page and 100 further graph nodes
    ids = seeded_object_ids()[:150]
    ontology = seed().workspace.ontology
    assert ontology is not None
    links = [link.id for link in ontology.links[:3]]
    view = {"view": "graph", "object_ids": ids[:50], "graph": {"node_ids": ids[50:]}}
    database = Database(settings)
    try:
        async with database.sessions() as session:
            # When cara's view is resolved, counting its statements
            cara = await member_for(session, "cara")
            with counted(database) as statements:
                caras = await resolve(session, cara, ViewContext.model_validate(view))
            # Then it reads at most six statements
            assert len(statements) <= 6, statements

            # And ana's, with links and restricted sources, stays within the same bound
            ana = await member_for(session, "ana")
            linked = view | {"graph": {"node_ids": ids[50:], "link_ids": links}}
            with counted(database) as statements:
                await resolve(session, ana, ViewContext.model_validate(linked))
            assert len(statements) <= 6, statements
    finally:
        await database.close()

    # And all 150 resolve, only the first 50 with names
    assert len(caras.objects) == 150
    assert [item.id for item in caras.objects] == ids
    assert all(item.name for item in caras.objects[:50])
    assert all(item.name is None for item in caras.objects[50:])
    # And the render lists the named 50 and counts the rest
    text = render(caras)
    assert sum(line.startswith("- object id=") for line in text.splitlines()) == 50
    assert "not listed: 100 objects, 0 links" in text.splitlines()


async def test_render_starts_with_the_untrusted_heading_and_matches_the_pin(
    settings: Settings, seeded_org: org_fixture.Org
) -> None:
    # Given cara's graph view of Tan and Somchai
    text = render(await resolved(settings, "cara", graph_view(TAN, SOMCHAI)))

    # Then it starts with the untrusted heading and matches the pinned render
    assert text.startswith(HEADING + "\n")
    assert text == PINNED_RENDER


async def test_available_actions_follow_the_view_kind_and_the_team(
    settings: Settings, seeded_org: org_fixture.Org
) -> None:
    # Given cara on the graph and on the organisation admin screen
    graph = await resolved(settings, "cara", graph_view(TAN))
    admin = await resolved(settings, "cara", {"view": "admin.org", "title": "Organisation"})

    # Then the graph offers the pinned fourteen actions and the admin screen navigation only
    assert graph.available_actions == GRAPH_ACTIONS
    assert graph.can_propose is True
    assert admin.available_actions == (
        "open_entity",
        "open_entities",
        "open_graph",
        "open_review",
        "open_source",
        "ask",
    )

    # And a plain identity, not a member with a Team, is offered no proposal on the graph
    database = Database(settings)
    try:
        async with database.sessions() as session:
            plain = await resolve(
                session, Identity(id="cara"), ViewContext.model_validate(graph_view(TAN))
            )
    finally:
        await database.close()
    assert plain.can_propose is False
    assert plain.available_actions == tuple(
        action for action in GRAPH_ACTIONS if not action.startswith("propose_")
    )


async def test_a_client_available_actions_field_is_422(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given cara's conversation
    cara = client_as("cara")
    url = await conversation(cara)

    # When a turn's view carries an action list, or an unknown key inside the graph
    listed = graph_view(TAN) | {"available_actions": ["propose_link"]}
    nested = graph_view(TAN) | {"graph": {"node_ids": [], "actions": []}}
    for view, key in ((listed, "available_actions"), (nested, "actions")):
        sent = await cara.post(
            f"{url}/turns", json=turn_body("Which links matter?", view, "evidence_search")
        )

        # Then it is refused as an extra field
        assert sent.status_code == 422, sent.text
        detail = sent.json()["detail"]
        assert detail[0]["type"] == "extra_forbidden"
        assert detail[0]["loc"][-1] == key

    # And the conversation still has no turn
    assert (await cara.get(url)).json()["turns"] == []


async def test_a_view_over_16_kib_is_422_and_16_kib_is_accepted(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given cara's conversations and views whose serialized form is 16385 and 16384 bytes
    cara = client_as("cara")
    over, limit = view_of_size(16385), view_of_size(16384)

    # When each is sent with a turn
    refused = await cara.post(
        f"{await conversation(cara)}/turns",
        json=turn_body("Which links matter?", over, "evidence_search"),
    )
    accepted = await cara.post(
        f"{await conversation(cara)}/turns",
        json=turn_body("Which links matter?", limit, "evidence_search"),
    )

    # Then the larger view is too large and the 16 KiB one is accepted
    assert (refused.status_code, refused.json()) == (422, TOO_LARGE)
    assert accepted.status_code == 202, accepted.text


BASE_VIEW: Final = graph_view(TAN)
LIMITS: Final[dict[str, dict[str, Any]]] = {
    "title 121": BASE_VIEW | {"title": "t" * 121},
    "route 301": BASE_VIEW | {"route": "/" * 301},
    "query 201": BASE_VIEW | {"query": "q" * 201},
    "sort 81": BASE_VIEW | {"sort": "s" * 81},
    "page 0": BASE_VIEW | {"page": 0},
    "object_ids 51": BASE_VIEW | {"object_ids": [f"O{i}" for i in range(51)]},
    "selection_ids 11": BASE_VIEW | {"selection_ids": [f"O{i}" for i in range(11)]},
    "node_ids 151": BASE_VIEW | {"graph": {"node_ids": [f"O{i}" for i in range(151)]}},
    "link_ids 301": BASE_VIEW | {"graph": {"link_ids": [f"L{i}" for i in range(301)]}},
    "hidden_type_ids 21": BASE_VIEW | {"graph": {"hidden_type_ids": [f"T{i}" for i in range(21)]}},
    "hidden_link_type_ids 41": BASE_VIEW
    | {"graph": {"hidden_link_type_ids": [f"T{i}" for i in range(41)]}},
    "highlight ids 21": BASE_VIEW
    | {"graph": {"highlight": {"kind": "path", "ids": [f"O{i}" for i in range(21)]}}},
    "highlight kind other": BASE_VIEW | {"graph": {"highlight": {"kind": "other"}}},
    "view nope": BASE_VIEW | {"view": "nope"},
    "empty id": BASE_VIEW | {"object_ids": [""]},
    "id of 81 characters": BASE_VIEW | {"focus_id": "x" * 81},
    "title with NUL": BASE_VIEW | {"title": "a\x00b"},
}


@pytest.mark.parametrize("view", LIMITS.values(), ids=LIMITS.keys())
async def test_view_limits_are_enforced(
    org: org_fixture.Org, client_as: Clients, view: dict[str, Any]
) -> None:
    # Given cara's conversation
    cara = client_as("cara")
    url = await conversation(cara)

    # When a turn's view breaks one limit
    sent = await cara.post(
        f"{url}/turns", json=turn_body("Which links matter?", view, "evidence_search")
    )

    # Then it is refused with FastAPI's validation body
    assert sent.status_code == 422, sent.text
    assert isinstance(sent.json()["detail"], list)


async def test_the_turn_stores_and_returns_asked_from(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given cara on the graph with Tan and Somchai
    cara = client_as("cara")
    url = await conversation(cara)
    expected = {"view": "graph", "title": "Graph", "object_count": 2}

    # When she asks from there
    sent = await ask(cara, url, "Which links matter?", graph_view(TAN, SOMCHAI), "evidence_search")

    # Then the turn, the conversation and the stored row hold where she asked from
    assert sent["asked_from"] == expected
    assert (await last_turn(cara, url))["asked_from"] == expected
    assert (await turn_row(settings, sent["id"])).asked_from == expected


async def test_asked_from_counts_only_visible_objects(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given ana, who sees Tan but not FIRST_CASE
    ana = client_as("ana")

    # When she asks from a view of both, and from one of Tan and an unknown id
    hidden = await ask(
        ana,
        await conversation(ana),
        "Which links matter?",
        graph_view(TAN, FIRST_CASE),
        "evidence_search",
    )
    unknown = await ask(
        ana,
        await conversation(ana),
        "Which links matter?",
        graph_view(TAN, "OBJ-X"),
        "evidence_search",
    )

    # Then each counts one object, the same way
    assert hidden["asked_from"] == {"view": "graph", "title": "Graph", "object_count": 1}
    assert hidden["asked_from"] == unknown["asked_from"]


async def test_a_turn_without_a_view_has_no_asked_from(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given cara asking without a view
    cara = client_as("cara")
    url = await conversation(cara)
    sent = await ask(cara, url, "Which links matter?", None, "evidence_search")

    # Then the row stores nothing and the turn has no asked_from key
    assert (await turn_row(settings, sent["id"])).asked_from is None
    assert "asked_from" not in sent
    assert "asked_from" not in await last_turn(cara, url)


async def test_asked_from_round_trips_through_a_backup_and_is_left_out_when_absent(
    settings: Settings,
    restore_settings: Settings,  # noqa: F811 - the shared fixture
    seeded_org: org_fixture.Org,
    client_as: Clients,
) -> None:
    # Given cara's turns with and without a view
    cara = client_as("cara")
    viewed = await ask(
        cara,
        await conversation(cara),
        "Which links matter?",
        graph_view(TAN, SOMCHAI),
        "evidence_search",
    )
    plain = await ask(
        cara, await conversation(cara), "Which links matter?", None, "evidence_search"
    )

    # When the worker has answered them, and the workspace is exported, restored into a fresh
    # schema and exported again
    await finish(settings)
    await finish(settings)
    destination = settings.data_dir / "copilot-backup.json"
    await export_backup(settings, destination)
    restored_file = settings.data_dir / "copilot-restored.json"
    await import_backup(restore_settings, destination)
    await export_backup(restore_settings, restored_file)

    def chat_turns(path: Path) -> dict[str, dict[str, Any]]:
        payload = json.loads(Envelope.model_validate_json(path.read_text()).payload)
        return {turn["id"]: turn for turn in payload["chat_turns"]}

    exported, again = chat_turns(destination), chat_turns(restored_file)

    # Then the turn with a view keeps asked_from, the other has no key, and both survive
    assert exported[viewed["id"]]["asked_from"] == viewed["asked_from"]
    assert "asked_from" not in exported[plain["id"]]
    # And the turn with a view keeps its visible view ids, the other has no key
    assert exported[viewed["id"]]["view_ids"] == sorted([TAN, SOMCHAI])
    assert "view_ids" not in exported[plain["id"]]
    assert again == exported


async def test_the_personal_trace_keeps_the_visible_view_only(
    copilot: Settings, tmp_path: Path
) -> None:
    async with copilot_clients(copilot) as clients:
        # Given ana on Tan's page, which also names FIRST_CASE (hidden from her)
        ana = clients["ana"]
        url = await conversation(ana)

        # When she asks the co-pilot and the worker answers
        sent = await ask(ana, url, "QA:copilot_view What is this?", detail_view(TAN, FIRST_CASE))
        await finish(copilot)
        shown = await ana.get(f"{url}/turns/{sent['id']}/trace")

    # Then the stored trace keeps only the visible part of the view
    stored = await trace_of(copilot, sent["id"])
    assert stored["view"]["object_ids"] == [TAN]
    assert stored["view"]["focus_id"] == TAN
    assert shown.status_code == 200, shown.text
    assert shown.json()["view"]["object_ids"] == [TAN]
    # And the model saw the untrusted view without the hidden id
    [message] = user_messages(tmp_path)[:1]
    assert message["untrusted_current_view"].startswith(HEADING)
    assert FIRST_CASE not in json.dumps(user_messages(tmp_path))
    assert FIRST_CASE not in json.dumps(stored)


async def test_a_turn_whose_view_object_is_later_hidden_is_hidden_with_its_trace(
    copilot: Settings,
) -> None:
    await interpol_shape_holds()
    # Given ana's Team, which reads no seed-ontograph-seed record, granted Somchai's only name
    await grant(copilot, ANA_TEAM, INTERPOL)
    async with copilot_clients(copilot) as clients:
        # And ana's turn A on Tan's page that also lists Somchai, and turn B on Tan alone
        ana = clients["ana"]
        url_a, url_b = await conversation(ana), await conversation(ana)
        turn_a = await ask(ana, url_a, "QA:copilot_view What is this?", detail_view(TAN, SOMCHAI))
        await finish(copilot)
        turn_b = await ask(ana, url_b, "QA:copilot_view What is this?", detail_view(TAN))
        await finish(copilot)
        before_a, before_b = await last_turn(ana, url_a), await last_turn(ana, url_b)
        trace_a = await trace_of(copilot, turn_a["id"])
        # And A's tools read only Tan, so A and B cite the same references
        assert [step["call"]["object_id"] for step in trace_a["tools"]] == [TAN]
        assert all(not step["call"].get("other_object_id") for step in trace_a["tools"])
        assert before_a["run"]["status"] == before_b["run"]["status"] == "completed"
        references = before_b["run"]["analytical_result"]["references"]
        assert before_a["run"]["analytical_result"]["references"] == references
        assert references
        assert trace_a["view"]["object_ids"] == [TAN, SOMCHAI]
        assert (await ana.get(f"/api/objects/{SOMCHAI}")).status_code == 200

        # When ana's Team loses the source of Somchai's only name
        await revoke(copilot, ANA_TEAM, INTERPOL)
        assert (await ana.get(f"/api/objects/{SOMCHAI}")).status_code == 404
        assert (await ana.get(f"/api/objects/{TAN}")).status_code == 200

        # Then A is hidden with its trace, because its view named Somchai
        assert await last_turn(ana, url_a) == HiddenTurn(id=turn_a["id"], sequence=1).model_dump(
            mode="json"
        )
        hidden = await ana.get(f"{url_a}/turns/{turn_a['id']}/trace")
        assert (hidden.status_code, hidden.json()) == (404, NOT_FOUND)
        # And B, which cites the same evidence, stays visible with its trace
        after_b = await last_turn(ana, url_b)
        assert "hidden" not in after_b
        assert after_b["run"]["analytical_result"]["references"] == references
        assert (await ana.get(f"{url_b}/turns/{turn_b['id']}/trace")).status_code == 200


async def test_a_turn_whose_view_link_is_later_hidden_is_hidden_with_its_trace(
    copilot: Settings,
) -> None:
    await interpol_shape_holds()
    # Given ana's Team, which reads no seed-ontograph-seed record, granted the link's source
    await grant(copilot, ANA_TEAM, INTERPOL)
    async with copilot_clients(copilot) as clients:
        # And ana's turn A on a graph of Tan whose only link is Somchai's Interpol link
        ana = clients["ana"]
        url_a, url_b = await conversation(ana), await conversation(ana)
        linked = graph_view(TAN) | {"graph": {"node_ids": [TAN], "link_ids": [SOMCHAI_LINK]}}
        turn_a = await ask(ana, url_a, "QA:copilot_view What is this?", linked)
        await finish(copilot)
        # And turn B on the same graph without that link
        turn_b = await ask(ana, url_b, "QA:copilot_view What is this?", graph_view(TAN))
        await finish(copilot)
        assert (await trace_of(copilot, turn_a["id"]))["view"]["graph"]["link_ids"] == [
            SOMCHAI_LINK
        ]
        assert (await last_turn(ana, url_a))["run"]["status"] == "completed"
        assert (await last_turn(ana, url_b))["run"]["status"] == "completed"

        # When ana's Team loses the link's source
        await revoke(copilot, ANA_TEAM, INTERPOL)

        # Then A is hidden with its trace, and B stays visible with its trace
        assert await last_turn(ana, url_a) == HiddenTurn(id=turn_a["id"], sequence=1).model_dump(
            mode="json"
        )
        hidden = await ana.get(f"{url_a}/turns/{turn_a['id']}/trace")
        assert (hidden.status_code, hidden.json()) == (404, NOT_FOUND)
        assert "hidden" not in await last_turn(ana, url_b)
        assert (await ana.get(f"{url_b}/turns/{turn_b['id']}/trace")).status_code == 200


async def test_an_evidence_search_turn_whose_view_object_is_later_hidden_is_hidden(
    copilot: Settings,
) -> None:
    await interpol_shape_holds()
    # Given ana's Team granted the source of Somchai's only name
    await grant(copilot, ANA_TEAM, INTERPOL)
    async with copilot_clients(copilot) as clients:
        # And ana's evidence search turn A asked from a page listing Somchai and Tan, and turn B
        # asked from Tan's page alone
        ana = clients["ana"]
        url_a, url_b = await conversation(ana), await conversation(ana)
        question = "Which zirconium records matter?"
        turn_a = await ask(ana, url_a, question, detail_view(SOMCHAI, TAN), "evidence_search")
        await finish(copilot)
        turn_b = await ask(ana, url_b, question, detail_view(TAN), "evidence_search")
        await finish(copilot)
        assert (await last_turn(ana, url_a))["asked_from"]["object_count"] == 2
        assert (await last_turn(ana, url_b))["asked_from"]["object_count"] == 1

        def hits(response: httpx.Response) -> set[str]:
            return {hit["turn_id"] for hit in ok(response) if hit["turn_id"]}

        search = {"q": "zirconium"}
        assert {turn_a["id"], turn_b["id"]} <= hits(
            await ana.get("/api/conversations/search", params=search)
        )

        # When ana's Team loses that source
        await revoke(copilot, ANA_TEAM, INTERPOL)
        assert (await ana.get(f"/api/objects/{SOMCHAI}")).status_code == 404

        # Then A is hidden, so its count and title no longer show, in the conversation and in search
        assert await last_turn(ana, url_a) == HiddenTurn(id=turn_a["id"], sequence=1).model_dump(
            mode="json"
        )
        found = hits(await ana.get("/api/conversations/search", params=search))
        assert turn_a["id"] not in found
        # And B, asked from Tan alone, stays visible with its count
        after_b = await last_turn(ana, url_b)
        assert after_b["asked_from"]["object_count"] == 1
        assert turn_b["id"] in found


async def test_a_stored_next_step_naming_a_hidden_record_hides_the_turn(
    copilot: Settings,
) -> None:
    # Given cara's completed co-pilot turn on Tan's page
    async with copilot_clients(copilot) as clients:
        cara = clients["cara"]
        url = await conversation(cara)
        await ask(cara, url, "QA:copilot_view What is this?", detail_view(TAN))
        await finish(copilot)
        run = Run.model_validate((await last_turn(cara, url))["run"])
    assert run.analytical_result is not None
    # And ana's lineage, with FIRST_CASE and a link she cannot see
    database = Database(copilot)
    try:
        async with database.sessions() as session:
            visibility = await visibility_for(session, await member_for(session, "ana"))
    finally:
        await database.close()
    records = frozenset({FIRST_CASE, "LINK-H"})
    lineage = TurnLineage(visibility, frozenset(), frozenset(), {}, frozenset(), records)
    with_evidence = TurnLineage(
        visibility, frozenset({"E-H"}), frozenset(), {}, frozenset(), records
    )

    def stepped(action: str, **params: Any) -> Run:
        step = NextStep(label="Go there", action=action, params=params)
        result = run.analytical_result
        assert result is not None
        return run.model_copy(
            update={"analytical_result": result.model_copy(update={"next_steps": (step,)})}
        )

    # Then a stored step naming a hidden object, link or evidence hides the turn
    assert lineage.allows(stepped("open_entity", object_id=FIRST_CASE), ()) is False
    assert lineage.allows(stepped("propose_retire_link", link_id="LINK-H"), ()) is False
    assert with_evidence.allows(stepped("open_source", evidence_id="E-H"), ()) is False
    # And one naming a visible object does not
    assert lineage.allows(stepped("open_entity", object_id=TAN), ()) is True
    assert with_evidence.allows(stepped("open_entity", object_id=TAN), ()) is True


async def test_copilot_view_answers_citing_the_focus_object(copilot: Settings) -> None:
    async with copilot_clients(copilot) as clients:
        # Given cara on Tan's page
        cara = clients["cara"]
        url = await conversation(cara)

        # When she asks the co-pilot what she is looking at
        sent = await ask(cara, url, "QA:copilot_view What is this?", detail_view(TAN))
        await finish(copilot)
        turn = await last_turn(cara, url)
    trace = await trace_of(copilot, sent["id"])

    # Then it inspects the focus object and answers citing it, offering the graph step
    assert [(s["call"]["tool"], s["call"]["object_id"]) for s in trace["tools"]] == [
        ("inspect_object", TAN)
    ]
    assert trace["outcome"] == "completed", trace
    result = turn["run"]["analytical_result"]
    assert turn["run"]["status"] == "completed", turn
    assert len(result["claims"]) >= 1
    assert result["next_steps"] == [
        {
            "label": "Show this entity on the graph",
            "action": "open_graph",
            "params": {"object_ids": [TAN]},
        }
    ]
    assert "dropped_next_steps" not in trace
