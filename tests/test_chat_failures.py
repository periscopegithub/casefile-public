import ast
from functools import cache
from pathlib import Path
from typing import Final, get_args

import pytest
from fastapi import HTTPException

import harbor
from harbor.chat_failures import TEMPLATES, FailureCode, FailureTemplate, classify_failure
from harbor.organisation_ai import STOP_REASONS, pause_reason
from harbor.personal_auth_types import ErrorCode

SOURCE: Final = Path(harbor.__file__).parent
ADMINISTRATOR_STOPS: Final = frozenset({"admin_stopped", "ai_paused"})
EXAMPLES: Final[dict[FailureCode, tuple[str, ...]]] = {
    "mode_unavailable": (
        "This assistant profile does not include the requested mode",
        "Hosted Live AI is not part of this assistant profile",
        "Live AI is not configured. Evidence search remains available.",
    ),
    "ai_unavailable": (
        "Organisation AI is not part of this assistant profile",
        "Organisation AI unavailable (rate_limited); no automatic retry",
        "Organisation AI worker is offline. Ask your operator to start it with --personal-ai.",
        "Assistant plugin eligibility is unavailable; dispatch refused. "
        "Check the tested release inventory; no automatic retry.",
        "Model lacks portable reasoning state; select another model",
        "Personal AI is not part of this assistant profile",
        "Personal AI unavailable (response_failed); no automatic retry",
        "Personal AI worker is offline. Start it with --personal-ai and retry.",
    ),
    "admin_stopped": (
        "Stopped: the AI administrator changed the model. Ask again; no automatic retry.",
    ),
    "ai_paused": (
        "Stopped: Organisation AI is paused (rate_limited). Ask again after the AI administrator "
        "tests it; no automatic retry.",
    ),
    "allowance_exhausted": (
        "Daily application model allowance exhausted; evidence search remains available",
    ),
    "provider_failed": (
        "Provider unavailable or quota exhausted; no paid fallback.",
        "Provider returned an unsuccessful response",
        "Provider returned no model content",
        "Provider request or structured response validation failed",
        "Model returned no answer or tool call",
    ),
    "answer_rejected": (
        "Answer must contain cited findings or explicitly abstain",
        "Uncited finding rejected",
        "Fabricated or out-of-context source reference rejected",
        "Incorrect source location rejected",
        "Unknown planner object in retrieval plan",
        "Inline reference is not attached to this claim: [[R2]] (cited by another claim)",
        "Answer contains an unsupported inline reference: [[R7]] (not a retrieved reference)",
        'Answer contains a reference that was not retrieved: "R9"',
        "An answer without supporting references must abstain",
        "Numeric assertions must use retrieved reference markers, not generated numbers",
        "Comparison direction differs from the selected order",
        "Comparison must use the explicitly selected run order",
        "Response or sources could not be validated; no automatic retry",
        "Unknown or duplicate analytical tool call",
        "Unknown or disabled analytical tool: case_timeline",
        "Retrieved reference changed during the turn",
    ),
    "limit_reached": (
        "Analytical context limit reached; narrow the question",
        "Analytical tool-call limit reached",
        "Analytical model-request limit reached; narrow the question",
        "Analytical tool output exceeds its bound",
        "Analytical time limit reached; no automatic retry",
        "Too many quantitative claims; narrow the question",
    ),
    "context_invalid": (
        "Selected object metadata exceeds context limit",
        "Unknown selected object in conversation context",
        "Quantitative reference is outside the pinned runs",
    ),
    "interrupted": (
        "Organisation AI connection or access changed; the turn was stopped",
        "The assistant profile changed after this question was queued; ask it again",
        "Organisation AI connection or model changed; no automatic retry",
        "Organisation AI was interrupted; no automatic retry. Submit a new turn explicitly.",
        "Live AI was interrupted; no automatic retry. Submit a new turn explicitly.",
        "Worker lease expired; retry limit reached",
        "Personal analytical turn is no longer active",
        "Personal connection or model changed; reconnect and retry",
        "Personal AI was interrupted; no automatic retry. Submit a new turn explicitly.",
    ),
    "access_revoked": (
        "Access was revoked before completion",
        "403: Investigator role required",
    ),
    "unexpected": (
        "Unexpected assistant error (KeyError); no automatic retry",
        "Unexpected assistant error; no automatic retry",
        "Private analytical trace is unavailable",
        "Private analytical trace integrity mismatch",
    ),
}
CASES: Final = [(code, sentence) for code, sentences in EXAMPLES.items() for sentence in sentences]


def matches(template: FailureTemplate, text: str) -> bool:
    return text.startswith(template.text) if template.prefix else text == template.text


@cache
def literals(module: str) -> frozenset[str]:
    """String constants (adjacent literals already joined) and the leading text of f-strings."""
    nodes = list(ast.walk(ast.parse((SOURCE / module).read_text(encoding="utf-8"))))
    tails = {
        id(part) for node in nodes if isinstance(node, ast.JoinedStr) for part in node.values[1:]
    }
    return frozenset(
        node.value
        for node in nodes
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in tails
    )


@pytest.mark.parametrize(("code", "sentence"), CASES)
def test_each_stored_sentence_maps_to_its_code(code: FailureCode, sentence: str) -> None:
    # Given a stored sentence on a failed turn, or on a cancelled one for administrator stops.
    status = "cancelled" if code in ADMINISTRATOR_STOPS else "failed"
    # When the turn is classified, then it gets its code.
    assert classify_failure(status, sentence) == code


def test_every_template_has_an_example_and_every_code_a_template() -> None:
    # Given the examples, then each template matches one and each of the 12 codes is reachable.
    sentences = [sentence for _, sentence in CASES]
    assert [t.text for t in TEMPLATES if not any(matches(t, s) for s in sentences)] == []
    assert {t.code for t in TEMPLATES} == set(get_args(FailureCode)) == set(EXAMPLES)
    assert len(get_args(FailureCode)) == 12


def test_user_cancels_and_unfinished_or_completed_turns_have_no_code() -> None:
    # Given a user cancel, which stores no error, and turns that have not failed.
    assert classify_failure("cancelled", None) is None
    assert classify_failure("cancelled", "") is None
    assert classify_failure("completed", None) is None
    for status in ("queued", "running", "completed"):
        assert classify_failure(status, "Analytical tool-call limit reached") is None


def test_failures_without_a_known_sentence_are_unexpected() -> None:
    # Given a timed-out hosted turn, whose stored str(TimeoutError()) is empty, and new sentences.
    assert classify_failure("failed", "") == "unexpected"
    assert classify_failure("failed", None) == "unexpected"
    assert classify_failure("failed", "totally new") == "unexpected"
    assert classify_failure("cancelled", "totally new") == "unexpected"


def test_every_administrator_stop_and_pause_reason_is_classified() -> None:
    # Given each reason organisation_ai.stop_questions stores on the turns it cancels.
    for reason in STOP_REASONS.values():
        assert classify_failure("cancelled", reason) == "admin_stopped", reason
    for code in ErrorCode:
        assert classify_failure("cancelled", pause_reason(code.value)) == "ai_paused", code


def test_http_errors_stored_by_the_worker_keep_their_status_prefix() -> None:
    # Given a hosted turn whose author lost the investigator role while it was queued.
    error = str(HTTPException(403, "Investigator role required"))[:500]
    # Then worker.execute_job's stored str(exc) still reads as revoked access.
    assert classify_failure("failed", error) == "access_revoked"


@pytest.mark.parametrize(
    "template", [t for t in TEMPLATES if t.module], ids=lambda t: f"{t.module}: {t.text}"
)
def test_each_template_is_still_a_literal_in_its_module(template: FailureTemplate) -> None:
    # Given the string literals of the module that raises or stores the sentence.
    assert template.module is not None
    found = literals(template.module)
    # Then one equals the template, or starts with it for a prefix template.
    assert any(matches(template, literal) for literal in found), (
        f"src/harbor/{template.module} has no string literal "
        f"{'starting with' if template.prefix else 'equal to'} {template.text!r}"
    )
