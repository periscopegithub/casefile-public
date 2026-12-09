import pytest

from harbor.analytical_contracts import (
    AnalyticalClaim,
    AnalyticalContext,
    AnalyticalToolCall,
    ComparisonReference,
    EvidenceReference,
    ModelAnswer,
    PublishedRunRef,
    SummaryReference,
)
from harbor.analytical_validation import (
    quantitative_claim,
    tool_parameters,
    validate_answer,
    validate_tool_scope,
)
from harbor.inference import InferenceUnavailable


def summary(run: str, value: int) -> SummaryReference:
    return SummaryReference(
        id=f"ref-{run}",
        summary_id="accounts",
        run_id=run,
        input_revision_id=f"input-{run}",
        result_sha256="a" * 64,
        group_index=0,
        group_key='[{"property":"institution","value":"Harbor Bank"}]',
        measure="account_count",
        value=value,
        contributing_count=value,
        missing_count=0,
        null_count=0,
        unit="count",
    )


def test_model_cannot_relabel_a_later_reference_as_the_older_count() -> None:
    older, later = summary("older", 2), summary("later", 1)
    answer = ModelAnswer(
        interpretation="The older result is [[ref-later]].",
        claims=(
            AnalyticalClaim(
                interpretation="The older published run has [[ref-later]] accounts.",
                reference_ids=(later.id,),
            ),
        ),
        limitations=("The older total is [[ref-later]].",),
        abstained=False,
    )
    result = validate_answer(answer, {older.id: older, later.id: later})
    assert "older" not in result.interpretation
    assert all("older" not in text for text in result.limitations)
    assert "Published run later" in result.claims[0].interpretation
    assert "input-later" in result.claims[0].interpretation
    assert "account_count" in result.claims[0].interpretation
    assert result.references == (later,)


def test_inline_reference_must_belong_to_its_own_claim() -> None:
    older, later = summary("older", 2), summary("later", 1)
    answer = ModelAnswer(
        interpretation="Published results.",
        claims=(
            AnalyticalClaim(interpretation="[[ref-later]]", reference_ids=(older.id,)),
            AnalyticalClaim(interpretation="[[ref-later]]", reference_ids=(later.id,)),
        ),
        limitations=(),
        abstained=False,
    )
    with pytest.raises(InferenceUnavailable, match="claim"):
        validate_answer(answer, {older.id: older, later.id: later})


def test_selected_order_is_not_silently_replaced_with_chronology() -> None:
    older, later = summary("older", 2), summary("later", 1)
    context = AnalyticalContext(
        runs=(
            PublishedRunRef(summary_id="accounts", run_id="later"),
            PublishedRunRef(summary_id="accounts", run_id="older"),
        )
    )
    answer = ModelAnswer(
        interpretation="Published results.",
        claims=(AnalyticalClaim(interpretation="[[ref-older]]", reference_ids=(older.id,)),),
        limitations=(),
        abstained=False,
    )
    result = validate_answer(answer, {older.id: older, later.id: later}, context)
    assert "Selected run B" in result.claims[0].interpretation
    assert "Published run older" in result.claims[0].interpretation


@pytest.mark.parametrize("tool", ["inspect_summary", "contributions", "compare_summaries"])
def test_unselected_run_cannot_replace_a_pinned_run(tool: str) -> None:
    context = AnalyticalContext(runs=(PublishedRunRef(summary_id="accounts", run_id="older"),))
    call = AnalyticalToolCall.model_validate(
        {
            "tool": tool,
            "summary_id": "accounts",
            "run_id": "unselected",
        }
    )
    with pytest.raises(InferenceUnavailable, match="pinned"):
        validate_tool_scope(call, context)


def test_comparison_must_preserve_explicit_selection_direction() -> None:
    context = AnalyticalContext(
        runs=(
            PublishedRunRef(summary_id="accounts", run_id="later"),
            PublishedRunRef(summary_id="accounts", run_id="older"),
        )
    )
    call = AnalyticalToolCall(
        tool="compare_summaries", summary_id="accounts", run_id="later", other_run_id="older"
    )
    validate_tool_scope(call, context)
    with pytest.raises(InferenceUnavailable, match="order"):
        validate_tool_scope(
            call.model_copy(update={"run_id": "older", "other_run_id": "later"}), context
        )
    reference = ComparisonReference(
        id="comparison",
        summary_id="accounts",
        earlier_run_id="later",
        later_run_id="older",
        group_key="[]",
        measure="count",
        earlier=1,
        later=2,
        difference="1",
        change="changed",
    )
    claim = quantitative_claim(reference, context)
    assert (
        "from Selected run A" in claim.interpretation
        and "to Selected run B" in claim.interpretation
    )


def test_tool_schema_exposes_only_pinned_identifiers_without_changing_unpinned_tools() -> None:
    context = AnalyticalContext(runs=(PublishedRunRef(summary_id="accounts", run_id="older"),))
    schema = tool_parameters(context)
    properties = schema["properties"]
    assert isinstance(properties, dict)
    run = properties["run_id"]
    assert isinstance(run, dict) and run["enum"] == ["older"]
    assert "enum" not in AnalyticalToolCall.model_json_schema()["properties"]["run_id"]


@pytest.mark.parametrize("order", [("older", "later"), ("later", "older")])
def test_tool_schema_fixes_the_comparison_target_to_selection_b(order: tuple[str, str]) -> None:
    context = AnalyticalContext(
        runs=tuple(PublishedRunRef(summary_id="accounts", run_id=run) for run in order)
    )
    properties = tool_parameters(context)["properties"]
    assert isinstance(properties, dict)
    run, other = properties["run_id"], properties["other_run_id"]
    assert isinstance(run, dict) and run["enum"] == list(order)
    assert isinstance(other, dict) and other["enum"] == [order[1]]


def test_tool_schema_lists_pinned_measure_names_only_for_pinned_runs() -> None:
    context = AnalyticalContext(runs=(PublishedRunRef(summary_id="accounts", run_id="older"),))
    properties = tool_parameters(context, ("Accounts", "Balance"))["properties"]
    assert isinstance(properties, dict)
    measure = properties["measure"]
    assert isinstance(measure, dict) and measure["enum"] == ["", "Accounts", "Balance"]
    unpinned = tool_parameters(AnalyticalContext(), ("Accounts",))["properties"]
    assert isinstance(unpinned, dict) and "enum" not in unpinned["measure"]


@pytest.mark.parametrize("abstained", [False, True])
def test_words_only_explanation_is_shown_beside_server_rendered_results(abstained: bool) -> None:
    older = summary("older", 2)
    words = "No. The later input omits the reserve account, and the earlier input still holds it."
    answer = ModelAnswer(
        interpretation=words,
        claims=(AnalyticalClaim(interpretation="[[ref-older]]", reference_ids=(older.id,)),),
        limitations=("Model limitation wording.",),
        abstained=abstained,
    )
    result = validate_answer(answer, {older.id: older}, PINNED)
    fixed = (
        "Insufficient evidence to answer the question. "
        "Cited calculated results are provided only as context."
        if abstained
        else "Calculated results from the cited published runs are shown below."
    )
    assert result.interpretation == f"{words} {fixed}"
    assert result.claims == (quantitative_claim(older, PINNED),)
    assert "Model limitation wording." not in result.limitations


@pytest.mark.parametrize(
    "interpretation",
    ["The older run has [[ref-older]] accounts.", "The older run has 2 accounts.", ""],
)
def test_explanation_with_markers_or_digits_falls_back_to_the_fixed_sentence(
    interpretation: str,
) -> None:
    older = summary("older", 2)
    answer = ModelAnswer(
        interpretation=interpretation,
        claims=(AnalyticalClaim(interpretation="[[ref-older]]", reference_ids=(older.id,)),),
        limitations=(),
        abstained=False,
    )
    result = validate_answer(answer, {older.id: older}, PINNED)
    assert (
        result.interpretation == "Calculated results from the cited published runs are shown below."
    )


def test_abstention_with_contextual_totals_does_not_present_them_as_an_answer() -> None:
    reference = summary("older", 2)
    answer = ModelAnswer(
        interpretation="Cannot establish a conversion from the available sources.",
        claims=(AnalyticalClaim(interpretation="[[ref-older]]", reference_ids=(reference.id,)),),
        limitations=(),
        abstained=True,
    )
    result = validate_answer(answer, {reference.id: reference})
    assert result.abstained
    assert "Insufficient evidence" in result.interpretation
    assert "only as context" in result.interpretation


PINNED = AnalyticalContext(
    runs=(
        PublishedRunRef(summary_id="accounts", run_id="older"),
        PublishedRunRef(summary_id="accounts", run_id="later"),
    )
)


def comparison() -> ComparisonReference:
    return ComparisonReference(
        id="ref-comparison",
        summary_id="accounts",
        earlier_run_id="older",
        later_run_id="later",
        group_key='[{"property":"institution","value":"Harbor Bank"}]',
        measure="account_count",
        earlier=2,
        later=1,
        difference="-1",
        change="changed",
        unit="count",
    )


@pytest.mark.parametrize(
    "prose",
    [
        "Selected run A was published on 2026-09-29.",
        "The older run includes 2 accounts.",
        "Only page 1 of 3 was inspected.",
        "The total is １２０００ minor units.",
    ],
)
@pytest.mark.parametrize("kind", ["summary", "comparison"])
def test_server_rendered_answer_ignores_numbers_in_replaced_model_prose(
    prose: str, kind: str
) -> None:
    reference = summary("older", 2) if kind == "summary" else comparison()
    answer = ModelAnswer(
        interpretation=prose,
        claims=(
            AnalyticalClaim(
                interpretation=f"{prose} [[{reference.id}]]", reference_ids=(reference.id,)
            ),
        ),
        limitations=(prose,),
        abstained=False,
    )
    result = validate_answer(answer, {reference.id: reference}, PINNED)
    assert result.claims == (quantitative_claim(reference, PINNED),)
    assert result.references == (reference,)
    displayed = (result.interpretation, *result.limitations, result.claims[0].interpretation)
    assert all(prose not in text for text in displayed)


def test_mixed_source_and_calculated_answer_is_rendered_from_references() -> None:
    older = summary("older", 2)
    evidence = EvidenceReference(
        id="ref-evidence", evidence_id="E001", quote="Opened 2 accounts", locator="line 1"
    )
    answer = ModelAnswer(
        interpretation="E001 shows 2 accounts.",
        claims=(
            AnalyticalClaim(
                interpretation="E001 [[ref-evidence]] matches [[ref-older]].",
                reference_ids=(evidence.id, older.id),
            ),
        ),
        limitations=(),
        abstained=False,
    )
    result = validate_answer(answer, {older.id: older, evidence.id: evidence}, PINNED)
    assert result.claims == (
        AnalyticalClaim(
            interpretation="Retrieved supporting source: [[ref-evidence]].",
            reference_ids=(evidence.id,),
        ),
        quantitative_claim(older, PINNED),
    )


def test_replaced_model_prose_still_cannot_cite_unretrieved_markers() -> None:
    older = summary("older", 2)
    answer = ModelAnswer(
        interpretation="See [[ref-invented]] for 2 accounts.",
        claims=(AnalyticalClaim(interpretation="[[ref-older]]", reference_ids=(older.id,)),),
        limitations=(),
        abstained=False,
    )
    with pytest.raises(InferenceUnavailable, match="unsupported inline reference"):
        validate_answer(answer, {older.id: older}, PINNED)


@pytest.mark.parametrize(
    "interpretation,claim_text,claim_reference,expected",
    [
        (
            "Published results.",
            "[[ref-older]]",
            "ref-invented",
            'Answer contains a reference that was not retrieved: "ref-invented"',
        ),
        (
            "See [[ACC-101]].",
            "[[ref-older]]",
            "ref-older",
            "Answer contains an unsupported inline reference: [[ACC-101]] "
            "(not a retrieved reference)",
        ),
        (
            "Compare [[ref-later]].",
            "[[ref-older]]",
            "ref-older",
            "Answer contains an unsupported inline reference: [[ref-later]] "
            "(retrieved but not cited by any claim)",
        ),
        (
            "Published results.",
            "[[ref-older]] and [[ref-later]]",
            "ref-older",
            "Inline reference is not attached to this claim: [[ref-later]] "
            "(retrieved but not cited by any claim)",
        ),
        (
            "Published results.",
            "[[ACC-101]]",
            "ref-older",
            "Inline reference is not attached to this claim: [[ACC-101]] "
            "(not a retrieved reference)",
        ),
    ],
)
def test_rejected_citation_is_named_in_the_error(
    interpretation: str, claim_text: str, claim_reference: str, expected: str
) -> None:
    older, later = summary("older", 2), summary("later", 1)
    answer = ModelAnswer(
        interpretation=interpretation,
        claims=(AnalyticalClaim(interpretation=claim_text, reference_ids=(claim_reference,)),),
        limitations=(),
        abstained=False,
    )
    with pytest.raises(InferenceUnavailable) as error:
        validate_answer(answer, {older.id: older, later.id: later}, PINNED)
    assert str(error.value) == expected


def test_marker_cited_by_another_claim_is_named_in_the_error() -> None:
    older, later = summary("older", 2), summary("later", 1)
    answer = ModelAnswer(
        interpretation="Published results.",
        claims=(
            AnalyticalClaim(interpretation="[[ref-later]]", reference_ids=(older.id,)),
            AnalyticalClaim(interpretation="[[ref-later]]", reference_ids=(later.id,)),
        ),
        limitations=(),
        abstained=False,
    )
    with pytest.raises(InferenceUnavailable) as error:
        validate_answer(answer, {older.id: older, later.id: later}, PINNED)
    assert str(error.value) == (
        "Inline reference is not attached to this claim: [[ref-later]] (cited by another claim)"
    )


def test_rejected_citation_is_recorded_as_one_bounded_printable_line() -> None:
    older = summary("older", 2)
    answer = ModelAnswer(
        interpretation="See [[line one\nline two‮" + "x" * 200 + "]].",
        claims=(AnalyticalClaim(interpretation="[[ref-older]]", reference_ids=(older.id,)),),
        limitations=(),
        abstained=False,
    )
    with pytest.raises(InferenceUnavailable) as error:
        validate_answer(answer, {older.id: older}, PINNED)
    assert str(error.value) == (
        "Answer contains an unsupported inline reference: [[line one line two "
        + "x" * 61
        + "…]] (not a retrieved reference)"
    )


def test_calculated_reference_outside_the_pinned_runs_is_still_rejected() -> None:
    unpinned = summary("unselected", 3)
    answer = ModelAnswer(
        interpretation="Published results.",
        claims=(
            AnalyticalClaim(interpretation="[[ref-unselected]]", reference_ids=(unpinned.id,)),
        ),
        limitations=(),
        abstained=False,
    )
    with pytest.raises(InferenceUnavailable, match="pinned"):
        validate_answer(answer, {unpinned.id: unpinned}, PINNED)


def test_displayed_abstention_still_rejects_generated_numbers() -> None:
    answer = ModelAnswer(
        interpretation="Only 2 accounts could be found.",
        claims=(),
        limitations=(),
        abstained=True,
    )
    with pytest.raises(InferenceUnavailable, match="Numeric assertions"):
        validate_answer(answer, {}, PINNED)


@pytest.mark.parametrize("pinned_scope", [True, False])
def test_plugin_tools_are_scoped_to_the_pinned_runs(pinned_scope: bool) -> None:
    context = AnalyticalContext(runs=(PublishedRunRef(summary_id="accounts", run_id="older"),))
    outside = AnalyticalToolCall(tool="summary_peek", summary_id="accounts", run_id="unselected")
    with pytest.raises(InferenceUnavailable, match="outside the pinned runs"):
        validate_tool_scope(outside, context, pinned_scope)
    other = AnalyticalToolCall(tool="summary_peek", summary_id="other-summary")
    with pytest.raises(InferenceUnavailable, match="outside the pinned runs"):
        validate_tool_scope(other, context, pinned_scope)
    validate_tool_scope(
        AnalyticalToolCall(tool="summary_peek", summary_id="accounts", run_id="older"),
        context,
        pinned_scope,
    )
    validate_tool_scope(AnalyticalToolCall(tool="case_timeline", query="HL-104"), context)


@pytest.mark.parametrize("tool", ["search_evidence", "list_summaries", "inspect_object"])
def test_unpinned_runs_named_by_any_tool_fail_closed(tool: str) -> None:
    context = AnalyticalContext(runs=(PublishedRunRef(summary_id="accounts", run_id="older"),))
    call = AnalyticalToolCall(tool=tool, summary_id="accounts", run_id="unselected")
    with pytest.raises(InferenceUnavailable, match="outside the pinned runs"):
        validate_tool_scope(call, context)
    validate_tool_scope(call.model_copy(update={"run_id": "older"}), context)
