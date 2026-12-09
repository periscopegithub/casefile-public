import json
from pathlib import Path
from typing import Any, Final

import pytest
from pydantic import ValidationError

from harbor.analytical_contracts import NextStep
from harbor.assistant import prompt_text
from harbor.assistant.ui_actions import (
    ACTIONS,
    CATALOG,
    RecordIds,
    available_actions,
    describe,
    named_records,
    signatures,
    step_records,
)
from harbor.auth import Identity, Member
from harbor.org_rules import TeamNode
from harbor.view_contracts import VIEW_KINDS, ViewKind

FIXTURE: Final = Path(__file__).with_name("fixtures") / "ui-actions-v1.json"
TEAM: Final = TeamNode("T0001", None, "Root", "Global", "Global", "read_approve")
CARA: Final = Member(
    id="cara", display_name="Cara", team=TEAM, is_admin=False, readable=frozenset()
)
NO_TEAM: Final = Member(
    id="zoe", display_name="Zoe", team=None, is_admin=True, readable=frozenset()
)
EVERY_VIEW: Final = (
    "open_entity",
    "open_entities",
    "open_graph",
    "open_review",
    "open_source",
    "propose_task",
    "ask",
)
ADMIN: Final = ("open_entity", "open_entities", "open_graph", "open_review", "open_source", "ask")
ENTITIES_LIST: Final = (
    "open_entity",
    "open_entities",
    "open_compare",
    "open_graph",
    "open_review",
    "open_source",
    "propose_entity",
    "propose_task",
    "ask",
)
ENTITIES_DETAIL: Final = (
    "open_entity",
    "open_entities",
    "open_compare",
    "open_graph",
    "open_review",
    "open_source",
    "propose_link",
    "propose_entity",
    "propose_change",
    "propose_retire_link",
    "propose_task",
    "ask",
)
ENTITIES_COMPARE: Final = (
    "open_entity",
    "open_entities",
    "open_compare",
    "open_graph",
    "open_review",
    "open_source",
    "propose_link",
    "propose_entity",
    "propose_task",
    "ask",
)
GRAPH: Final = (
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
EXPECTED: Final[dict[ViewKind | None, tuple[str, ...]]] = {
    "dashboard": EVERY_VIEW,
    "entities.list": ENTITIES_LIST,
    "entities.detail": ENTITIES_DETAIL,
    "entities.compare": ENTITIES_COMPARE,
    "graph": GRAPH,
    "review": EVERY_VIEW,
    "sources": EVERY_VIEW,
    "sources.detail": EVERY_VIEW,
    "data": EVERY_VIEW,
    "insights": EVERY_VIEW,
    "hypotheses": EVERY_VIEW,
    "automation": EVERY_VIEW,
    "schema": EVERY_VIEW,
    "admin.org": ADMIN,
    "admin.users": ADMIN,
    "admin.team": ADMIN,
    "settings.ai": ADMIN,
    None: EVERY_VIEW,
}
PROPOSE: Final = (
    "propose_link",
    "propose_entity",
    "propose_change",
    "propose_retire_link",
    "propose_task",
)
SIGNATURES: Final = (
    "open_entity(object_id); open_entities(type_id, q?); open_compare(object_ids 2-10); "
    "open_graph(object_ids 1-10); open_review(proposal_id?); open_source(evidence_id); "
    "graph_expand(object_id); graph_find_path(from_id, to_id); graph_filter_types(type_ids "
    "1-20); graph_select(object_ids 1-10); propose_link(source_id, target_id, link_type_id?); "
    "propose_entity(type_id?); propose_change(object_id); propose_retire_link(link_id); "
    "propose_task(title); ask(question)"
)
LONG_ID: Final = "x" * 81
VALID: Final[list[tuple[str, dict[str, Any]]]] = [
    ("open_entity", {"object_id": "A"}),
    ("open_entities", {"type_id": "person"}),
    ("open_entities", {"type_id": "person", "q": "Tan"}),
    ("open_compare", {"object_ids": ["A", "B"]}),
    ("open_compare", {"object_ids": [f"O{i}" for i in range(10)]}),
    ("open_graph", {"object_ids": ["A"]}),
    ("open_review", {}),
    ("open_review", {"proposal_id": "P1"}),
    ("open_source", {"evidence_id": "E1"}),
    ("graph_expand", {"object_id": "A"}),
    ("graph_find_path", {"from_id": "A", "to_id": "B"}),
    ("graph_filter_types", {"type_ids": ["person", "phone"]}),
    ("graph_select", {"object_ids": ["A", "B"]}),
    ("propose_link", {"source_id": "A", "target_id": "B"}),
    ("propose_link", {"source_id": "A", "target_id": "B", "link_type_id": "knows"}),
    ("propose_entity", {}),
    ("propose_entity", {"type_id": "person"}),
    ("propose_change", {"object_id": "A"}),
    ("propose_retire_link", {"link_id": "L1"}),
    ("propose_task", {"title": "Check the phone records"}),
    ("ask", {"question": "Who is this?"}),
    ("ask", {"question": "x" * 300}),
    ("open_entity", {"object_id": "x" * 80}),
]
INVALID: Final[list[tuple[str, dict[str, Any]]]] = [
    ("open_entity", {}),
    ("open_entity", {"object_id": "A", "extra": "B"}),
    ("open_entity", {"object_id": 7}),
    ("open_entity", {"object_id": ""}),
    ("open_entity", {"object_id": LONG_ID}),
    ("open_entities", {"q": "Tan"}),
    ("open_entities", {"type_id": "person", "q": ""}),
    ("open_compare", {"object_ids": ["A"]}),
    ("open_compare", {"object_ids": [f"O{i}" for i in range(11)]}),
    ("open_compare", {"object_ids": ["A", "A"]}),
    ("open_compare", {"object_ids": "A"}),
    ("open_graph", {"object_ids": []}),
    ("open_graph", {"object_ids": [f"O{i}" for i in range(11)]}),
    ("open_graph", {"object_ids": [7]}),
    ("open_review", {"proposal_id": ""}),
    ("open_source", {}),
    ("graph_expand", {"object_id": LONG_ID}),
    ("graph_find_path", {"from_id": "A", "to_id": "A"}),
    ("graph_find_path", {"from_id": "A"}),
    ("graph_filter_types", {"type_ids": []}),
    ("graph_filter_types", {"type_ids": [f"T{i}" for i in range(21)]}),
    ("graph_select", {"object_ids": ["A", "A"]}),
    ("propose_link", {"source_id": "A", "target_id": "A"}),
    ("propose_link", {"source_id": "A", "target_id": "B", "link_type_id": ""}),
    ("propose_change", {"object_id": "A", "type_id": "person"}),
    ("propose_retire_link", {"link_id": 3}),
    ("propose_task", {"title": ""}),
    ("propose_task", {"title": "   "}),
    ("propose_task", {"title": "x" * 121}),
    ("ask", {"question": "Hi"}),
    ("ask", {"question": "x" * 301}),
    ("ask", {}),
]


def test_the_catalog_lists_the_sixteen_d12_actions_in_order_with_their_kinds() -> None:
    # Given the action catalog
    # Then it lists the sixteen D12 actions in order, each with its kind
    assert [(action.id, action.kind) for action in CATALOG] == [
        ("open_entity", "navigate"),
        ("open_entities", "navigate"),
        ("open_compare", "navigate"),
        ("open_graph", "navigate"),
        ("open_review", "navigate"),
        ("open_source", "navigate"),
        ("graph_expand", "present"),
        ("graph_find_path", "present"),
        ("graph_filter_types", "present"),
        ("graph_select", "present"),
        ("propose_link", "propose"),
        ("propose_entity", "propose"),
        ("propose_change", "propose"),
        ("propose_retire_link", "propose"),
        ("propose_task", "propose"),
        ("ask", "ask"),
    ]
    assert list(ACTIONS) == [action.id for action in CATALOG]


@pytest.mark.parametrize("view_kind", [*VIEW_KINDS, None])
def test_each_action_is_offered_on_the_d12_views(view_kind: ViewKind | None) -> None:
    # Given a member with a Team on the view (or without a view)
    # When the catalog lists what is available there
    # Then it lists exactly the D12 table's actions, in catalog order
    assert available_actions(view_kind, CARA) == EXPECTED[view_kind]


def test_admin_and_settings_views_offer_navigate_and_ask_only() -> None:
    # Given the four administration and settings views
    for view_kind in ("admin.org", "admin.users", "admin.team", "settings.ai"):
        # When a member with a Team is on them
        offered = available_actions(view_kind, CARA)

        # Then only navigation and ask are offered: no proposal, not even a task
        assert {ACTIONS[action].kind for action in offered} == {"navigate", "ask"}
        assert offered == ADMIN


def test_propose_actions_need_a_member_with_a_team() -> None:
    # Given readers without a Team: a plain identity, a member without a Team and no one
    for reader in (Identity(id="cara"), NO_TEAM, None):
        for view_kind in (*VIEW_KINDS, None):
            # Then no view offers them a proposal
            offered = available_actions(view_kind, reader)
            assert [action for action in offered if action.startswith("propose_")] == []
            assert offered == tuple(a for a in EXPECTED[view_kind] if a not in PROPOSE)

    # And a member with a Team gets all five where the views allow them
    assert {
        action
        for view_kind in (*VIEW_KINDS, None)
        for action in available_actions(view_kind, CARA)
        if action.startswith("propose_")
    } == set(PROPOSE)


def test_no_action_approves_or_writes() -> None:
    # Given the catalog
    # Then every action only navigates, presents, prefills a proposal or asks
    assert {action.kind for action in CATALOG} <= {"navigate", "present", "propose", "ask"}
    # And no action approves, submits, deletes or writes
    for action in CATALOG:
        assert not any(word in action.id for word in ("approve", "submit", "delete", "write"))


@pytest.mark.parametrize(
    ("action", "params", "valid"),
    [*((a, p, True) for a, p in VALID), *((a, p, False) for a, p in INVALID)],
)
def test_param_schemas_accept_and_refuse(action: str, params: dict[str, Any], valid: bool) -> None:
    # Given decoded JSON params (lists as Python lists, never tuples)
    model = ACTIONS[action].params
    if not valid:
        # Then params that are missing, extra, mistyped, out of bounds or not distinct are refused
        with pytest.raises(ValidationError):
            model.model_validate(params)
        return

    # When valid params are validated and kept
    kept = model.model_validate(params).model_dump(mode="json", exclude_none=True)

    # Then they are kept as given, as JSON-safe values that round-trip through json
    assert kept == params
    assert json.loads(json.dumps(kept)) == kept


def test_a_task_title_is_stripped() -> None:
    # Given a task title with surrounding spaces
    # Then the kept title is stripped
    validated = ACTIONS["propose_task"].params.model_validate({"title": "  Check it  "})
    assert validated.model_dump(mode="json", exclude_none=True) == {"title": "Check it"}


def test_signatures_match_the_prompt() -> None:
    # Given the catalog's signatures
    # Then the prompt's next-step list is exactly them, as the contract spells it
    assert signatures() == prompt_text.NEXT_STEP_ACTIONS == SIGNATURES


def test_the_catalog_description_matches_the_web_fixture() -> None:
    # Given the fixture Task 28 mirrors in the web app
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))

    # Then the catalog describes itself exactly as the fixture does
    assert describe() == fixture
    assert FIXTURE.read_text(encoding="utf-8") == json.dumps(fixture, indent=2) + "\n"


def test_named_records_reads_ids_from_the_tool_output_shapes() -> None:
    # Given data shaped like the tools' outputs
    data = {
        "path": {
            "object_ids": ["A", "B", "C"],
            "steps": [
                {
                    "link_id": "L-AB",
                    "type_id": "knows",
                    "source_id": "A",
                    "target_id": "B",
                    "evidence_ids": ["EV-IGNORED"],
                },
                {"id": "L-BC", "type_id": "pays", "source_id": "B", "target_id": "C"},
            ],
            "common_neighbours": [{"id": "N", "type_id": "person", "name": "Nora 2"}],
        },
        "object": {"id": "D", "type_id": "vehicle", "name": "Van"},
        "items": [{"id": "Q", "type_id": "phone", "values": {"number": "+65 8123 4567"}}],
        "evidence": [{"evidence_id": "E1", "entity_ids": ["X1", "X2"]}],
        "pair": {"object_id": "P1", "other_object_id": "P2", "from_id": "F", "to_id": "T"},
        "retired": {"link_id": "L-R"},
        "nested": [[{"object_id": "Z"}], ["plain string", 3, None]],
    }

    # When the ids are read
    found = named_records(data)

    # Then objects, links, evidence and types are told apart
    assert found == RecordIds(
        objects=frozenset({"A", "B", "C", "N", "D", "Q", "X1", "X2", "P1", "P2", "F", "T", "Z"}),
        links=frozenset({"L-AB", "L-BC", "L-R"}),
        evidence=frozenset({"E1"}),
        object_types=frozenset({"person", "vehicle", "phone"}),
        link_types=frozenset({"knows", "pays"}),
    )
    assert named_records("A") == named_records([]) == named_records(None) == RecordIds()


def test_step_records_names_the_ids_a_step_points_at() -> None:
    # Given next steps of several actions
    def step(action: str, **params: Any) -> NextStep:
        return NextStep(label="Go", action=action, params=params)

    # Then each names the ids its params point at, by record kind
    assert step_records(
        step("propose_link", source_id="A", target_id="B", link_type_id="knows")
    ) == RecordIds(objects=frozenset({"A", "B"}), link_types=frozenset({"knows"}))
    assert step_records(step("open_compare", object_ids=["A", "B"])) == RecordIds(
        objects=frozenset({"A", "B"})
    )
    assert step_records(step("open_source", evidence_id="E1")) == RecordIds(
        evidence=frozenset({"E1"})
    )
    assert step_records(step("open_review", proposal_id="P1")) == RecordIds(
        proposals=frozenset({"P1"})
    )
    assert step_records(step("propose_retire_link", link_id="L1")) == RecordIds(
        links=frozenset({"L1"})
    )
    assert step_records(step("graph_filter_types", type_ids=["person"])) == RecordIds(
        object_types=frozenset({"person"})
    )
    assert step_records(step("open_entities", type_id="person", q="A")) == RecordIds(
        object_types=frozenset({"person"})
    )
    assert step_records(step("ask", question="Who is A?")) == RecordIds()
    assert step_records(step("propose_task", title="Check A")) == RecordIds()
