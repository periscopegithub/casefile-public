import json
from pathlib import Path
from typing import Any, Final

import org_fixture
import pytest
from copilot_support import (
    FOREIGN_ID,
    SOMCHAI,
    TAN,
    ask,
    conversation,
    copilot_clients,
    copilot_config,
    finish,
    graph_view,
    last_turn,
    trace_of,
    user_messages,
)
from pydantic import ValidationError
from seed_support import seeded
from test_graph_tools_contract import STORED_TRACE

from harbor.analytical_contracts import (
    AnalyticalClaim,
    AnalyticalContext,
    AnalyticalResult,
    AnalyticalTrace,
    ModelAnswer,
    NextStep,
    SummaryReference,
)
from harbor.analytical_validation import validate_answer
from harbor.assistant.next_steps import filter_steps
from harbor.assistant.runtime import RESERVED, load_assistant
from harbor.assistant.seams import NEXT_STEPS, TOOLS, TurnState
from harbor.assistant.ui_actions import RecordIds, available_actions
from harbor.auth import Identity, Member
from harbor.config import Settings
from harbor.database import Database
from harbor.org_rules import TeamNode
from harbor.plugins import Context, PluginError
from harbor.store import load_workspace
from harbor.view_context import ResolvedLink, ResolvedObject, ResolvedView
from harbor.view_contracts import GraphView, ViewContext

pytestmark = pytest.mark.anyio
TEAM: Final = TeamNode("T0001", None, "Root", "Global", "Global", "read_approve")
CARA: Final = Member(
    id="cara", display_name="Cara", team=TEAM, is_admin=False, readable=frozenset()
)
LINK: Final = "L-TAN-SOMCHAI"
GRAPH: Final = ViewContext(
    view="graph",
    title="Graph",
    route="/graph",
    object_ids=(TAN, SOMCHAI),
    selection_ids=(TAN, SOMCHAI),
    graph=GraphView(node_ids=(TAN, SOMCHAI), link_ids=(LINK,)),
)
RESOLVED: Final = ResolvedView(
    view=GRAPH,
    objects=(
        ResolvedObject(TAN, "person", "Tan Wei Ming"),
        ResolvedObject(SOMCHAI, "person", "Somchai Rattanakorn"),
    ),
    links=(ResolvedLink(LINK, "knows", TAN, SOMCHAI),),
    object_types=frozenset({"person", "phone"}),
    link_types=frozenset({"knows", "uses"}),
    available_actions=available_actions("graph", CARA),
    can_propose=True,
)
SUMMARY: Final = SummaryReference(
    id="S1",
    summary_id="summary",
    run_id="run",
    input_revision_id="revision",
    result_sha256="0" * 64,
    group_index=0,
    group_key='["Harbor Bank"]',
    measure="total",
    value=5,
    contributing_count=1,
    missing_count=0,
    null_count=0,
)


def turn_state(
    view: ResolvedView | None = RESOLVED,
    *,
    member: Identity | None = None,
    retrieved: RecordIds | None = None,
    numerals: set[str] | None = None,
) -> TurnState:
    trace = AnalyticalTrace(
        run_id="run-1",
        user_id="cara",
        model="scripted",
        context=AnalyticalContext(),
        outcome="running",
        connection_generation="test-generation",
    )
    state = TurnState(
        context=AnalyticalContext(), tools=load_assistant(()).ctx.get(TOOLS), trace=trace
    )
    state.view, state.member = view, member
    state.retrieved = retrieved or RecordIds()
    state.numerals = numerals or set()
    return state


def step(action: str, label: str = "Go there", **params: Any) -> NextStep:
    return NextStep(label=label, action=action, params=params)


def answer(*steps: NextStep) -> ModelAnswer:
    return ModelAnswer(
        interpretation="Nothing is cited.",
        claims=(),
        limitations=(),
        abstained=True,
        next_steps=steps,
    )


def kept(steps: ModelAnswer) -> list[dict[str, Any]]:
    return [item.model_dump(mode="json") for item in steps.next_steps]


@pytest.fixture
async def copilot(settings: Settings, org: org_fixture.Org, tmp_path: Path) -> Settings:
    await seeded(settings)
    return copilot_config(settings, tmp_path)


def test_a_valid_step_is_kept_with_normalized_params() -> None:
    # Given steps the graph view allows, one with a null optional param and one with a list
    steps = (
        step("open_review"),
        step("propose_link", source_id=TAN, target_id=SOMCHAI, link_type_id=None),
        step("graph_select", object_ids=[TAN, SOMCHAI]),
    )

    # When the policy filters them
    filtered, dropped = filter_steps(answer(*steps), turn_state())

    # Then all are kept, the null param left out and the list kept as a list
    assert dropped == 0
    assert kept(filtered) == [
        {"label": "Go there", "action": "open_review", "params": {}},
        {
            "label": "Go there",
            "action": "propose_link",
            "params": {"source_id": TAN, "target_id": SOMCHAI},
        },
        {"label": "Go there", "action": "graph_select", "params": {"object_ids": [TAN, SOMCHAI]}},
    ]
    assert isinstance(filtered.next_steps[2].params["object_ids"], list)


def test_an_unknown_action_is_dropped_and_counted() -> None:
    # Given a step whose action is not in the catalog, beside a valid one
    steps = (step("approve_proposal", proposal_id="P1"), step("open_entity", object_id=TAN))

    # When the policy filters them
    filtered, dropped = filter_steps(answer(*steps), turn_state())

    # Then the unknown one is dropped and counted
    assert (dropped, [s["action"] for s in kept(filtered)]) == (1, ["open_entity"])


def test_an_action_unavailable_on_the_view_is_dropped_and_counted() -> None:
    # Given a propose_change step on the graph, which offers no change proposals
    filtered, dropped = filter_steps(answer(step("propose_change", object_id=TAN)), turn_state())

    # Then it is dropped and counted
    assert (dropped, kept(filtered)) == (1, [])


@pytest.mark.parametrize(
    "bad",
    [
        step("open_entity"),
        step("open_entity", object_id=TAN, extra="x"),
        step("open_entity", object_id=7),
        step("graph_select", object_ids=[TAN, *(f"O{i}" for i in range(10))]),
    ],
    ids=["missing key", "extra key", "a number for an id", "eleven ids"],
)
def test_bad_params_are_dropped_and_counted(bad: NextStep) -> None:
    # Given a step with bad params
    filtered, dropped = filter_steps(answer(bad), turn_state())

    # Then it is dropped and counted
    assert (dropped, kept(filtered)) == (1, [])


@pytest.mark.parametrize(
    "outside",
    [
        step("open_entity", object_id=FOREIGN_ID),
        step("propose_retire_link", link_id="LINK-X"),
        step("open_source", evidence_id="E-X"),
        step("open_review", proposal_id="P-X"),
        step("open_entities", type_id="nope"),
        step("graph_find_path", from_id=TAN, to_id=FOREIGN_ID),
    ],
    ids=["object", "link", "evidence", "proposal", "unregistered type", "one end"],
)
def test_an_id_outside_the_view_and_the_tool_results_is_dropped_and_counted(
    outside: NextStep,
) -> None:
    # Given a step naming an id neither the view nor this turn's tools showed
    filtered, dropped = filter_steps(
        answer(outside, step("open_entity", object_id=TAN)), turn_state()
    )

    # Then it is dropped and counted, and the step on a view object is kept
    assert (dropped, [s["params"] for s in kept(filtered)]) == (1, [{"object_id": TAN}])


def test_ids_from_tool_results_are_allowed() -> None:
    # Given ids this turn's tools returned
    retrieved = RecordIds(objects=frozenset({"Q1"}), evidence=frozenset({"E1"}))
    steps = (step("open_entity", object_id="Q1"), step("open_source", evidence_id="E1"))

    # When the policy filters steps naming them
    filtered, dropped = filter_steps(answer(*steps), turn_state(retrieved=retrieved))

    # Then both are kept
    assert (dropped, [s["action"] for s in kept(filtered)]) == (0, ["open_entity", "open_source"])


def test_a_label_with_an_invented_number_or_a_marker_is_dropped() -> None:
    # Given labels with a copied number, an invented one and a reference marker
    steps = (
        step("open_entity", "Call 65", object_id=TAN),
        step("open_entity", "Call 99", object_id=TAN),
        step("open_entity", "See [[R1]]", object_id=TAN),
    )

    # When the policy filters them with only 65 seen in the tool results
    filtered, dropped = filter_steps(answer(*steps), turn_state(numerals={"65"}))

    # Then only the copied number survives
    assert (dropped, [s["label"] for s in kept(filtered)]) == (2, ["Call 65"])


def test_without_a_view_only_the_every_view_actions_survive() -> None:
    # Given a turn without a resolved view, whose tools returned Tan
    retrieved = RecordIds(objects=frozenset({TAN}))
    steps = answer(
        step("open_entity", object_id=TAN),
        step("propose_task", title="Check Tan's phones"),
        step("graph_expand", object_id=TAN),
    )

    # When the asker is a member with a Team
    filtered, dropped = filter_steps(steps, turn_state(None, member=CARA, retrieved=retrieved))

    # Then the every-view actions survive, propose_task included, and graph_expand is dropped
    assert (dropped, [s["action"] for s in kept(filtered)]) == (1, ["open_entity", "propose_task"])

    # And without a member, or with a plain identity, propose_task is dropped too
    for member in (None, Identity(id="cara")):
        filtered, dropped = filter_steps(
            steps, turn_state(None, member=member, retrieved=retrieved)
        )
        assert (dropped, [s["action"] for s in kept(filtered)]) == (2, ["open_entity"])


async def test_with_the_view_row_switched_off_the_user_message_has_no_view(
    copilot: Settings, tmp_path: Path
) -> None:
    # Given the default profile with the current-view row switched off
    patch = tmp_path / "no-view.yml"
    patch.write_text(
        "replace:\n  - id: context-current-view\n    disabled: true\n", encoding="utf-8"
    )
    config = copilot.model_copy(update={"assistant_profile_patch": patch})
    async with copilot_clients(config) as clients:
        # When cara asks from the graph
        cara = clients["cara"]
        url = await conversation(cara)
        sent = await ask(cara, url, "QA:copilot_view What is this?", graph_view(TAN))
        await finish(config)
        turn = await last_turn(cara, url)

    # Then the model is sent no view, the trace still records the send-time view, and the turn
    # completes
    assert user_messages(tmp_path)
    assert all("untrusted_current_view" not in message for message in user_messages(tmp_path))
    assert (await trace_of(config, sent["id"]))["view"]["object_ids"] == [TAN]
    assert turn["run"]["status"] == "completed", turn


def test_a_model_answer_takes_at_most_three_steps_with_short_labels() -> None:
    # Given steps the schema allows: three, with 80-character labels
    answer(*(step("open_entity", "x" * 80, object_id=TAN) for _ in range(3)))

    # Then a fourth step or an 81-character label fails the answer schema
    with pytest.raises(ValidationError):
        answer(*(step("open_entity", object_id=TAN) for _ in range(4)))
    with pytest.raises(ValidationError):
        step("open_entity", "x" * 81, object_id=TAN)


def test_steps_survive_quantitative_rendering() -> None:
    # Given an answer citing a calculated result, with a next step
    cited = ModelAnswer(
        interpretation="The total is shown below.",
        claims=(AnalyticalClaim(interpretation="Total [[S1]].", reference_ids=("S1",)),),
        limitations=(),
        abstained=False,
        next_steps=(step("open_entity", object_id=TAN),),
    )

    # When the server renders it
    result = validate_answer(cited, {"S1": SUMMARY})

    # Then the claims are rendered from the reference and the step is kept
    assert result.claims[0].reference_ids == ("S1",)
    assert result.next_steps == cited.next_steps


def test_an_answer_and_a_trace_without_steps_dump_as_before() -> None:
    # Given an answer, a result and a trace without steps, drops or a view
    plain = ModelAnswer(interpretation="None.", claims=(), limitations=(), abstained=True)
    result = AnalyticalResult(**plain.model_dump(), references=())
    trace = AnalyticalTrace.model_validate_json(STORED_TRACE)

    # Then none of the new keys is dumped, and a stored trace round-trips byte for byte
    assert "next_steps" not in plain.model_dump() and "next_steps" not in result.model_dump()
    assert "next_steps" not in json.loads(result.model_dump_json())
    dumped = json.loads(trace.model_dump_json())
    assert "dropped_next_steps" not in dumped and "view" not in dumped
    assert trace.model_dump_json() == STORED_TRACE


def test_policy_next_steps_is_mandatory_and_reserved(tmp_path: Path) -> None:
    # Given a patch switching the next-steps policy off
    patch = tmp_path / "no-steps.yml"
    patch.write_text("replace:\n  - id: policy-next-steps\n    disabled: true\n", encoding="utf-8")

    # Then it is refused
    with pytest.raises(PluginError, match="cannot be disabled"):
        load_assistant((str(patch),))
    # And the default assistant lists the row as mandatory
    plugins = load_assistant(()).describe()["plugins"]
    assert isinstance(plugins, list)
    row = next(p for p in plugins if isinstance(p, dict) and p["id"] == "policy-next-steps")
    assert (row["plugin"], row["mandatory"]) == ("harbor/policy-next-steps", True)
    # And an optional plugin cannot provide the reserved service
    assert NEXT_STEPS.name in RESERVED
    ctx = Context(reserved=RESERVED)
    with (
        ctx.scope("extra", mandatory=False),
        pytest.raises(PluginError, match="reserved for mandatory"),
    ):
        ctx.provide(NEXT_STEPS, filter_steps)


async def test_copilot_path_calls_analyze_path_on_the_view_and_offers_find_path(
    copilot: Settings,
) -> None:
    async with copilot_clients(copilot) as clients:
        # Given cara on the graph with Tan and Somchai selected
        cara = clients["cara"]
        url = await conversation(cara)

        # When she asks what links them
        sent = await ask(
            cara, url, "QA:copilot_path What links these two?", graph_view(TAN, SOMCHAI)
        )
        await finish(copilot)
        turn = await last_turn(cara, url)
    trace = await trace_of(copilot, sent["id"])

    # Then the path tool ran on the two view ids
    assert [
        (s["call"]["tool"], s["call"]["object_id"], s["call"]["other_object_id"], s["outcome"])
        for s in trace["tools"]
    ] == [("analyze_path", TAN, SOMCHAI, "completed")]
    # And the answer cites both objects' evidence
    result = turn["run"]["analytical_result"]
    cited = {ref for claim in result["claims"] for ref in claim["reference_ids"]}
    evidence = {r["evidence_id"]: r["id"] for r in result["references"] if r["kind"] == "evidence"}
    assert {f"JD-{TAN}", f"JD-{SOMCHAI}"} <= evidence.keys()
    assert {evidence[f"JD-{TAN}"], evidence[f"JD-{SOMCHAI}"]} <= cited
    # And it offers the find-path step, remembers where it was asked and dropped nothing
    assert result["next_steps"] == [
        {
            "label": "Find shortest path between these two",
            "action": "graph_find_path",
            "params": {"from_id": TAN, "to_id": SOMCHAI},
        }
    ]
    assert turn["asked_from"] == {"view": "graph", "title": "Graph", "object_count": 2}
    assert "dropped_next_steps" not in trace


async def test_copilot_propose_offers_a_prefilled_link_and_creates_nothing(
    copilot: Settings,
) -> None:
    async with copilot_clients(copilot) as clients:
        # Given cara on the graph, and what is in her review queue and the workspace
        cara = clients["cara"]
        queued = (await cara.get("/api/review/queue?tab=mine")).json()["items"]
        proposals = await proposal_count(copilot)
        url = await conversation(cara)

        # When the co-pilot suggests linking the two objects
        await ask(cara, url, "QA:copilot_propose Should these be linked?", graph_view(TAN, SOMCHAI))
        await finish(copilot)
        turn = await last_turn(cara, url)
        after = (await cara.get("/api/review/queue?tab=mine")).json()["items"]

    # Then it offers a prefilled link proposal and creates nothing
    assert turn["run"]["analytical_result"]["next_steps"] == [
        {
            "label": "Propose a link between these two",
            "action": "propose_link",
            "params": {"source_id": TAN, "target_id": SOMCHAI},
        }
    ]
    assert len(after) == len(queued)
    assert await proposal_count(copilot) == proposals


async def test_copilot_bad_step_drops_both_steps_and_counts_them(copilot: Settings) -> None:
    async with copilot_clients(copilot) as clients:
        # Given cara on the graph
        cara = clients["cara"]
        url = await conversation(cara)

        # When the model offers a step the graph does not allow and one naming a foreign id
        sent = await ask(
            cara, url, "QA:copilot_bad_step Check these two.", graph_view(TAN, SOMCHAI)
        )
        await finish(copilot)
        turn = await last_turn(cara, url)

    # Then the turn completes without steps and the trace counts both drops
    assert turn["run"]["status"] == "completed", turn
    assert "next_steps" not in turn["run"]["analytical_result"]
    assert (await trace_of(copilot, sent["id"]))["dropped_next_steps"] == 2


async def proposal_count(config: Settings) -> int:
    database = Database(config)
    try:
        async with database.sessions() as session:
            return len((await load_workspace(session, ontology=False)).proposals)
    finally:
        await database.close()
