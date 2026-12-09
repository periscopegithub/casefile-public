import json
from pathlib import Path
from typing import Final

import org_fixture
import pytest
from copilot_support import (
    ANAS_NUMBER,
    ANAS_PHONE,
    REJECTED,
    SOMCHAI,
    TAN,
    ask,
    conversation,
    copilot_clients,
    copilot_config,
    detail_view,
    finish,
    graph_view,
    last_turn,
    sent_outputs,
    trace_of,
    user_messages,
)
from seed_support import seeded

from harbor.analytical_contracts import (
    AnalyticalClaim,
    AnalyticalReference,
    EvidenceReference,
    ModelAnswer,
    SummaryReference,
)
from harbor.analytical_validation import numeral_tokens, validate_answer
from harbor.config import Settings
from harbor.inference import InferenceUnavailable
from harbor.view_context import ResolvedView, render
from harbor.view_contracts import ViewContext

pytestmark = pytest.mark.anyio
EVIDENCE: Final = EvidenceReference(id="R1", evidence_id="E1", quote="On record.", locator="l")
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
RETRIEVED: Final[dict[str, AnalyticalReference]] = {"R1": EVIDENCE, "S1": SUMMARY}
PHONE: Final = frozenset({"65", "8123", "4567"})


@pytest.fixture
async def copilot(settings: Settings, org: org_fixture.Org, tmp_path: Path) -> Settings:
    await seeded(settings)
    return copilot_config(settings, tmp_path)


def said(text: str, reference: str = "R1") -> ModelAnswer:
    return ModelAnswer(
        interpretation="Scripted answer.",
        claims=(AnalyticalClaim(interpretation=text, reference_ids=(reference,)),),
        limitations=(),
        abstained=False,
    )


def test_numeral_tokens_follow_the_d12_pattern() -> None:
    # Given prose with a phone number, a date, a decimal and a time
    # Then each numeral is one token, joined by the pattern's separators
    assert numeral_tokens("Call +65 8123 4567 on 2024-01-15, 3.5 km at 10:30.") == {
        "65",
        "8123",
        "4567",
        "2024-01-15",
        "3.5",
        "10:30",
    }


def test_a_numeral_copied_from_a_tool_output_passes() -> None:
    # Given a phone number the tools returned
    # When the answer copies it into prose
    result = validate_answer(said("Call +65 8123 4567 [[R1]]."), RETRIEVED, numerals=PHONE)

    # Then the answer is accepted as written
    assert result.claims[0].interpretation == "Call +65 8123 4567 [[R1]]."


def test_an_invented_numeral_is_refused_with_the_existing_sentence() -> None:
    # Given a phone number no tool returned
    # Then the answer is refused with the existing sentence
    with pytest.raises(InferenceUnavailable) as refused:
        validate_answer(said("Call +65 9999 0000 [[R1]]."), RETRIEVED, numerals=PHONE)
    assert str(refused.value) == REJECTED


def test_a_partial_or_longer_numeral_is_refused() -> None:
    # Given numbers that only overlap what the tools returned
    for text, allowed in (
        ("Call 812 [[R1]].", frozenset({"8123"})),
        ("Call +65 8123 4567 [[R1]].", frozenset({"65", "8123"})),
        ("Call 81234 [[R1]].", frozenset({"8123"})),
    ):
        # Then each is refused: a token must match exactly
        with pytest.raises(InferenceUnavailable, match="Numeric assertions"):
            validate_answer(said(text), RETRIEVED, numerals=allowed)


def test_numerals_the_pattern_misses_are_refused() -> None:
    # Given numeric characters that are not ASCII digits
    for text in ("Half is ½ [[R1]].", "There are 三 [[R1]]."):
        # Then they are refused whatever the tools returned
        with pytest.raises(InferenceUnavailable, match="Numeric assertions"):
            validate_answer(said(text), RETRIEVED, numerals=PHONE | {"½", "三"})


def test_markers_are_removed_before_the_check() -> None:
    # Given an answer whose only digits are in its reference markers
    retrieved: dict[str, AnalyticalReference] = {"R12": EVIDENCE.model_copy(update={"id": "R12"})}

    # Then it is accepted without any allowed numeral
    result = validate_answer(said("See [[R12]].", "R12"), retrieved)
    assert result.claims[0].reference_ids == ("R12",)


def test_without_allowed_numerals_any_digit_is_refused_as_before() -> None:
    # Given the default argument
    # Then any digit in prose is refused, as before the rule
    with pytest.raises(InferenceUnavailable) as refused:
        validate_answer(said("Call +65 8123 4567 [[R1]]."), RETRIEVED)
    assert str(refused.value) == REJECTED


def test_quantitative_answers_render_as_before() -> None:
    # Given an answer citing a calculated result with digits in its claim
    answer = said("The total is 424242 [[S1]].", "S1")

    # When it is validated with and without allowed numerals
    plain = validate_answer(answer, RETRIEVED)
    with_numerals = validate_answer(answer, RETRIEVED, numerals=frozenset({"5"}))

    # Then the server renders the claims the same way, from the reference
    assert plain == with_numerals
    assert "424242" not in plain.model_dump_json()
    assert plain.claims[0].reference_ids == ("S1",)


def test_the_rendered_view_adds_its_numerals() -> None:
    # Given a resolved view titled with a case number
    resolved = ResolvedView(
        view=ViewContext(view="dashboard", title="Case 2024-117"),
        objects=(),
        links=(),
        object_types=frozenset(),
        link_types=frozenset(),
        available_actions=("ask",),
        can_propose=False,
    )

    # Then its render's numerals include that number
    assert "2024-117" in numeral_tokens(render(resolved))


async def test_copilot_numeral_copies_a_phone_number_from_the_tool_output(
    copilot: Settings, tmp_path: Path
) -> None:
    async with copilot_clients(copilot) as clients:
        # Given cara on the page of ana's phone
        cara = clients["cara"]
        url = await conversation(cara)

        # When the co-pilot copies its number from the tool output
        await ask(cara, url, "QA:copilot_numeral What is the number?", detail_view(ANAS_PHONE))
        await finish(copilot)
        turn = await last_turn(cara, url)

    # Then the turn completes with the number in its claim, and the output held that number
    assert turn["run"]["status"] == "completed", turn
    claims = turn["run"]["analytical_result"]["claims"]
    assert ANAS_NUMBER in claims[0]["interpretation"]
    seen = set().union(*(numeral_tokens(output) for output in sent_outputs(tmp_path)))
    assert numeral_tokens(ANAS_NUMBER) <= seen


async def test_copilot_invented_number_is_refused(copilot: Settings, tmp_path: Path) -> None:
    async with copilot_clients(copilot) as clients:
        # Given cara on the graph with Tan and Somchai
        cara = clients["cara"]
        url = await conversation(cara)

        # When the co-pilot writes a phone number no output or view contains
        sent = await ask(
            cara,
            url,
            "QA:copilot_invented_number Give me a contact number.",
            graph_view(TAN, SOMCHAI),
        )
        await finish(copilot)
        turn = await last_turn(cara, url)

    # Then neither of its numbers was in what the model saw
    shown = [*sent_outputs(tmp_path), *(json.dumps(m) for m in user_messages(tmp_path))]
    assert sent_outputs(tmp_path)
    assert all({"9999", "0000"}.isdisjoint(numeral_tokens(text)) for text in shown)
    # And the turn fails with the existing sentence
    assert turn["run"]["status"] == "failed", turn
    assert turn["failure_code"] == "answer_rejected"
    assert turn["run"]["error"] == REJECTED
    assert (await trace_of(copilot, sent["id"]))["outcome"] == "failed"


async def test_copilot_number_echoed_from_its_own_tool_arguments_is_refused(
    copilot: Settings, tmp_path: Path
) -> None:
    async with copilot_clients(copilot) as clients:
        # Given cara on the graph with Tan and Somchai
        cara = clients["cara"]
        url = await conversation(cara)

        # When the co-pilot puts a number in a tool argument, the output echoes it, and the
        # answer repeats that number
        await ask(
            cara,
            url,
            "QA:copilot_echoed_number Give me a contact number.",
            graph_view(TAN, SOMCHAI),
        )
        await finish(copilot)
        turn = await last_turn(cara, url)

    # Then the output did echo it, yet the turn fails with the existing sentence
    assert any("9999" in numeral_tokens(output) for output in sent_outputs(tmp_path))
    assert turn["run"]["status"] == "failed", turn
    assert turn["failure_code"] == "answer_rejected"
    assert turn["run"]["error"] == REJECTED
