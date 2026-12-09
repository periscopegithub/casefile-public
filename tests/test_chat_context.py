from collections.abc import Callable

import pytest
from pydantic import JsonValue, TypeAdapter
from test_objects import HYPOTHESES, scenario_evidence, scenario_ontology

from harbor.analytical_contracts import (
    AnalyticalClaim,
    AnalyticalResult,
    ComparisonReference,
    SummaryReference,
)
from harbor.chat_context import BoundedConversation, ConversationContext
from harbor.graph_adapter import inspect_graph
from harbor.inference import Inference, InferenceUnavailable, Model, RetrievalPlan
from harbor.investigation import investigate
from harbor.schemas import (
    Citation,
    Evidence,
    Finding,
    Investigation,
    Run,
    ToolStep,
    Workspace,
    WorkspaceMeta,
)


class RecordingInference(Inference):
    def __init__(self, responses: list[RetrievalPlan | Investigation]) -> None:
        self.responses = list(responses)
        self.prompts: list[str] = []

    async def generate(self, prompt: str, model: type[Model]) -> Model:
        self.prompts.append(prompt)
        return model.model_validate(self.responses.pop(0).model_dump())


@pytest.fixture
def workspace() -> Workspace:
    evidence = scenario_evidence()
    return Workspace(
        meta=WorkspaceMeta(title="Operation Harbor Ledger"),
        evidence=evidence,
        hypotheses=list(HYPOTHESES),
        ontology=scenario_ontology(evidence),
    )


@pytest.fixture
def run() -> Run:
    return Run(
        id="current",
        question="What supports that?",
        status="queued",
        mode="evidence_search",
        created_at="2026-09-21T00:00:00Z",
    )


def answer(source: Evidence) -> Investigation:
    quote = source.content.splitlines()[-1]
    citation = Citation(evidence_id=source.id, quote=quote, locator=source.locator)
    return Investigation(
        summary="Review",
        findings=[Finding(statement=quote, kind="source_assertion", citations=[citation])],
        alternatives=[],
        gaps=[],
        next_steps=[],
    )


@pytest.fixture
def history(workspace: Workspace, run: Run) -> list[Run]:
    result = answer(workspace.evidence[0]).model_copy(
        update={
            "findings": [answer(workspace.evidence[i]).findings[0] for i in (0, 1, 7)],
        }
    )
    return [
        run.model_copy(
            update={
                "id": "prior",
                "question": "Compare Shipment HL-104 manifests",
                "status": "completed",
                "result": result,
            }
        )
    ]


@pytest.fixture
def graph_calls(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    calls: list[list[str]] = []

    def record(workspace: Workspace, entity_ids: list[str]) -> ToolStep:
        calls.append(entity_ids)
        return inspect_graph(workspace, entity_ids)

    monkeypatch.setattr("harbor.investigation.inspect_graph", record)
    return calls


@pytest.mark.anyio
async def test_search_accepts_optional_context_without_provider(
    workspace: Workspace,
    run: Run,
) -> None:
    # Given an evidence-only run and an inference fake with no available responses.
    inference = RecordingInference([])
    # When the caller explicitly supplies no conversation context.
    result = await investigate(workspace, run, inference, context=None)
    # Then the legacy search completes without any provider call.
    assert result.status == "completed"
    assert result.prompt_version == "investigator-v1"
    assert inference.prompts == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    "prior_question", ["Compare Shipment HL-104 manifests", "Why quantities differ?"]
)
@pytest.mark.parametrize(
    "selected_ids,with_history", [([], True), (["S001"], True), (["S001"], False)]
)
async def test_followup_retrieves_manifest_and_receipt_without_ai(
    workspace: Workspace,
    run: Run,
    history: list[Run],
    selected_ids: list[str],
    with_history: bool,
    prior_question: str,
) -> None:
    inference = RecordingInference([])
    context = ConversationContext(
        selected_ids=selected_ids,
        history=[history[0].model_copy(update={"question": prior_question})]
        if with_history
        else [],
    )
    result = await investigate(workspace, run, inference, context)
    assert result.result is not None
    citations = {c.evidence_id for f in result.result.findings for c in f.citations}
    assert {"E001", "E002", "E008"} <= citations
    assert "E003" not in citations
    assert result.prompt_version == "chat-investigator-v1"
    assert inference.prompts == []
    assert len(result.steps[1].evidence_ids) <= 12
    assert result.steps[0].tool == "conversation_context"
    assert result.steps[0].evidence_ids == []
    assert history[0].question not in result.steps[0].summary
    for finding in result.result.findings:
        assert finding.statement == finding.citations[0].quote


def test_context_retrieval_keeps_current_and_previous_question_hits(
    workspace: Workspace,
    history: list[Run],
) -> None:
    context = ConversationContext(selected_ids=["P001"], history=history).prepare(workspace)
    hits = context.retrieve(workspace, "Rowan")
    assert len(hits) <= 12
    assert {"E001", "E002", "E008", "E006", "E007"} <= {item.id for item in hits}


@pytest.mark.anyio
@pytest.mark.parametrize("selected_ids", [["missing"], ["P001"] * 6 + ["missing"]])
async def test_unknown_selection_rejected_before_provider(
    workspace: Workspace,
    run: Run,
    selected_ids: list[str],
    graph_calls: list[list[str]],
) -> None:
    inference = RecordingInference([])
    with pytest.raises(InferenceUnavailable, match="Unknown selected object"):
        await investigate(workspace, run, inference, ConversationContext(selected_ids=selected_ids))
    assert inference.prompts == []
    assert graph_calls == []


@pytest.mark.parametrize("text", ["x", '\x00"\\', "貨運😀"])
def test_context_bounds_last_six_turns_and_serialized_size(
    workspace: Workspace,
    history: list[Run],
    text: str,
) -> None:
    prior = history[0]
    assert prior.result is not None
    sources = [workspace.evidence[0].model_copy(update={"id": "outside-case"})]
    findings = [answer(source).findings[0] for source in sources + workspace.evidence[:8]]
    turns = [
        prior.model_copy(
            update={
                "question": str(i) + text * 20_000,
                "result": prior.result.model_copy(
                    update={
                        "summary": text * 20_000,
                        "findings": findings,
                    }
                ),
            }
        )
        for i in range(9)
    ]
    context = ConversationContext(selected_ids=["S001"] * 50, history=turns)
    bounded = context.prepare(workspace)
    assert len(bounded.to_json()) <= 12_000
    assert [turn.question[0] for turn in bounded.history] == list("345678")
    assert all(len(turn.question) <= 600 and len(turn.answer) <= 1000 for turn in bounded.history)
    assert [(e.id, e.name) for e in bounded.selected_entities] == [("S001", "Shipment HL-104")]
    assert len(context.history) == 9
    assert all(turn.evidence_ids == [f"E{i:03}" for i in range(1, 7)] for turn in bounded.history)


def test_personal_history_keeps_prior_answer_text_without_reference_ids(
    workspace: Workspace,
) -> None:
    reference = SummaryReference(
        id="summary:" + "a" * 64,
        summary_id="accounts",
        run_id="older",
        input_revision_id="input-older",
        result_sha256="b" * 64,
        group_index=2,
        group_key="[]",
        measure="Accounts",
        value=2,
        contributing_count=2,
        missing_count=0,
        null_count=0,
        unit="count",
    )
    prior = Run(
        id="prior",
        question="How many Harbor Bank USD accounts are included in the older run?",
        status="completed",
        mode="personal",
        created_at="2026-10-02T00:00:00Z",
        analytical_result=AnalyticalResult(
            interpretation="Calculated results from the cited published runs are shown below.",
            claims=(
                AnalyticalClaim(
                    interpretation=f"Selected run A; group index 2; Accounts: [[{reference.id}]].",
                    reference_ids=(reference.id,),
                ),
            ),
            limitations=("Only cited groups are represented.",),
            abstained=False,
            references=(reference,),
        ),
    )
    bounded = ConversationContext(history=[prior]).prepare(workspace)
    assert bounded.history[0].answer == (
        "Calculated results from the cited published runs are shown below.\n"
        "Selected run A; group index 2; Accounts: [cited]."
    )
    assert reference.id not in bounded.to_json()


def personal(question: str, *references: SummaryReference | ComparisonReference) -> Run:
    return Run(
        id=question,
        question=question,
        status="completed",
        mode="personal",
        created_at="2026-10-02T00:00:00Z",
        analytical_result=AnalyticalResult(
            interpretation="Calculated results." if references else "I cannot do that.",
            claims=tuple(
                AnalyticalClaim(interpretation=f"Result [[{r.id}]].", reference_ids=(r.id,))
                for r in references
            ),
            limitations=(),
            abstained=not references,
            references=references,
        ),
    )


def test_personal_history_keeps_the_opening_and_latest_comparison_beyond_six_turns(
    workspace: Workspace,
) -> None:
    summary = SummaryReference(
        id="summary:" + "a" * 64,
        summary_id="accounts",
        run_id="older",
        input_revision_id="input-older",
        result_sha256="b" * 64,
        group_index=2,
        group_key="[]",
        measure="Accounts",
        value=2,
        contributing_count=2,
        missing_count=0,
        null_count=0,
        unit="count",
    )
    comparison = ComparisonReference(
        id="comparison:" + "c" * 64,
        summary_id="accounts",
        earlier_run_id="older",
        later_run_id="later",
        group_key="[]",
        measure="Accounts",
        earlier=2,
        later=1,
        difference="-1",
        change="changed",
        unit="count",
    )
    runs = [
        personal("opening", summary),
        personal("first change", comparison),
        personal("second change", comparison),
        *(personal(f"refusal {i}") for i in range(7)),
    ]
    bounded = ConversationContext(history=runs).prepare(workspace)
    assert [turn.question for turn in bounded.history] == [
        "opening",
        "second change",
        *(f"refusal {i}" for i in range(1, 7)),
    ]
    assert bounded.history[1].answer == "Calculated results.\nResult [cited]."


def test_context_excludes_incomplete_history(workspace: Workspace, run: Run) -> None:
    context = ConversationContext(history=[run])
    assert context.prepare(workspace).history == []


def test_context_defaults_are_independent() -> None:
    first, second = ConversationContext(), ConversationContext()
    first.selected_ids.append("S001")
    assert second.selected_ids == []
    assert second.history == []


@pytest.mark.anyio
async def test_live_includes_context_in_two_prompts_and_only_cites_retrieved_evidence(
    workspace: Workspace,
    run: Run,
    history: list[Run],
    graph_calls: list[list[str]],
) -> None:
    inference = RecordingInference(
        [
            RetrievalPlan(
                queries=["routine dispatch", "consulting", "Rowan"],
                entity_ids=["P001", "P002", "P003", "P004", "P005"],
            ),
            answer(workspace.evidence[0]),
        ]
    )
    result = await investigate(
        workspace,
        run.model_copy(update={"mode": "live"}),
        inference,
        ConversationContext(selected_ids=["S001"], history=history),
    )
    assert result.status == "completed"
    assert result.prompt_version == "chat-investigator-v1"
    assert len(inference.prompts) == 2
    assert graph_calls == [["S001", "P001", "P002", "P003", "P004"]]
    assert len(next(step for step in result.steps if step.tool == "timeline").evidence_ids) <= 30
    for prompt in inference.prompts:
        payload = TypeAdapter(dict[str, JsonValue]).validate_json(prompt[prompt.index("{") :])
        context = BoundedConversation.model_validate(payload["conversation_context"])
        assert context.history[0].question == history[0].question
        assert context.selected_entities[0].name == "Shipment HL-104"
        assert len(context.to_json()) <= 12_000


@pytest.mark.anyio
async def test_unknown_planner_entity_rejected_before_graph(
    workspace: Workspace,
    run: Run,
    graph_calls: list[list[str]],
) -> None:
    inference = RecordingInference([RetrievalPlan(queries=[], entity_ids=["outside-case"])])
    with pytest.raises(InferenceUnavailable, match="Unknown planner object"):
        await investigate(
            workspace,
            run.model_copy(update={"mode": "live"}),
            inference,
            ConversationContext(selected_ids=["S001"]),
        )
    assert graph_calls == []
    assert len(inference.prompts) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "change",
    [
        lambda c: c.model_copy(update={"quote": "invented quotation"}),
        lambda c: c.model_copy(update={"evidence_id": "outside-case"}),
        lambda c: c.model_copy(update={"locator": "wrong locator"}),
    ],
)
async def test_live_rejects_invalid_citation_with_context(
    workspace: Workspace,
    run: Run,
    change: Callable[[Citation], Citation],
) -> None:
    response = answer(workspace.evidence[0])
    finding = response.findings[0]
    invalid = response.model_copy(
        update={
            "findings": [
                finding.model_copy(
                    update={
                        "citations": [change(finding.citations[0])],
                    }
                )
            ]
        }
    )
    inference = RecordingInference([RetrievalPlan(queries=[]), invalid])
    with pytest.raises(InferenceUnavailable):
        await investigate(
            workspace,
            run.model_copy(update={"mode": "live"}),
            inference,
            ConversationContext(selected_ids=["S001"]),
        )


@pytest.mark.anyio
async def test_prior_answer_text_cannot_authorize_unretrieved_source(
    workspace: Workspace,
    run: Run,
    history: list[Run],
) -> None:
    assert history[0].result is not None
    prior = history[0].model_copy(
        update={
            "result": history[0].result.model_copy(
                update={
                    "summary": workspace.evidence[2].content,
                }
            )
        }
    )
    inference = RecordingInference([RetrievalPlan(queries=[]), answer(workspace.evidence[2])])
    with pytest.raises(InferenceUnavailable, match="out-of-context"):
        await investigate(
            workspace,
            run.model_copy(update={"mode": "live"}),
            inference,
            ConversationContext(selected_ids=["S001"], history=[prior]),
        )
