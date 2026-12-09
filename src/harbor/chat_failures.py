from dataclasses import dataclass
from typing import Final, Literal

FailureCode = Literal[
    "mode_unavailable",
    "ai_unavailable",
    "admin_stopped",
    "ai_paused",
    "allowance_exhausted",
    "provider_failed",
    "answer_rejected",
    "limit_reached",
    "context_invalid",
    "interrupted",
    "access_revoked",
    "unexpected",
]


@dataclass(frozen=True)
class FailureTemplate:
    code: FailureCode
    text: str
    prefix: bool
    module: str | None


def _templates(
    code: FailureCode, module: str | None, *texts: str, prefix: bool = False
) -> tuple[FailureTemplate, ...]:
    return tuple(FailureTemplate(code, text, prefix, module) for text in texts)


# Sentences as stored in JobRow.error; tests/test_chat_failures.py finds each one in its module
# under src/harbor. "403: " has no module: it is str(HTTPException) from worker.execute_job.
TEMPLATES: Final = (
    *_templates(
        "mode_unavailable",
        "worker.py",
        "This assistant profile does not include the requested mode",
    ),
    *_templates(
        "mode_unavailable",
        "investigation.py",
        "Hosted Live AI is not part of this assistant profile",
    ),
    *_templates(
        "mode_unavailable",
        "inference.py",
        "Live AI is not configured. Evidence search remains available.",
    ),
    *_templates(
        "ai_unavailable",
        "analytical_worker.py",
        "Organisation AI is not part of this assistant profile",
        "Organisation AI worker is offline. Ask your operator to start it with --personal-ai.",
    ),
    *_templates(
        "ai_unavailable", "analytical_worker.py", "Organisation AI unavailable (", prefix=True
    ),
    *_templates(
        "ai_unavailable",
        "assistant/plugin_eligibility.py",
        "Assistant plugin eligibility is unavailable; dispatch refused.",
        prefix=True,
    ),
    *_templates(
        "ai_unavailable",
        "analytical_engine.py",
        "Model lacks portable reasoning state; select another model",
    ),
    *_templates(
        "admin_stopped", "organisation_ai.py", "Stopped: the AI administrator ", prefix=True
    ),
    *_templates(
        "ai_paused", "organisation_ai.py", "Stopped: Organisation AI is paused (", prefix=True
    ),
    *_templates(
        "allowance_exhausted",
        "model_allowance.py",
        "Daily application model allowance exhausted; evidence search remains available",
    ),
    *_templates(
        "provider_failed",
        "inference.py",
        "Provider unavailable or quota exhausted; no paid fallback.",
        "Provider returned an unsuccessful response",
        "Provider returned no model content",
        "Provider request or structured response validation failed",
    ),
    *_templates("provider_failed", "analytical_engine.py", "Model returned no answer or tool call"),
    *_templates(
        "answer_rejected",
        "investigation.py",
        "Answer must contain cited findings or explicitly abstain",
        "Uncited finding rejected",
        "Fabricated or out-of-context source reference rejected",
        "Incorrect source location rejected",
        "Unknown planner object in retrieval plan",
    ),
    *_templates(
        "answer_rejected",
        "analytical_validation.py",
        "Inline reference is not attached to this claim",
        "Answer contains an unsupported inline reference",
        "Answer contains a reference that was not retrieved",
        prefix=True,
    ),
    *_templates(
        "answer_rejected",
        "analytical_validation.py",
        "An answer without supporting references must abstain",
        "Numeric assertions must use retrieved reference markers, not generated numbers",
        "Comparison direction differs from the selected order",
        "Comparison must use the explicitly selected run order",
    ),
    *_templates(
        "answer_rejected",
        "analytical_worker.py",
        "Response or sources could not be validated; no automatic retry",
    ),
    *_templates(
        "answer_rejected", "analytical_engine.py", "Unknown or duplicate analytical tool call"
    ),
    *_templates(
        "answer_rejected",
        "analytical_engine.py",
        "Unknown or disabled analytical tool: ",
        prefix=True,
    ),
    *_templates(
        "answer_rejected",
        "assistant/policies.py",
        "Retrieved reference changed during the turn",
    ),
    *_templates(
        "limit_reached",
        "analytical_engine.py",
        "Analytical context limit reached; narrow the question",
        "Analytical tool-call limit reached",
        "Analytical model-request limit reached; narrow the question",
    ),
    *_templates(
        "limit_reached", "assistant/policies.py", "Analytical tool output exceeds its bound"
    ),
    *_templates(
        "limit_reached",
        "analytical_worker.py",
        "Analytical time limit reached; no automatic retry",
    ),
    *_templates(
        "limit_reached",
        "analytical_validation.py",
        "Too many quantitative claims; narrow the question",
    ),
    *_templates(
        "context_invalid",
        "chat_context.py",
        "Selected object metadata exceeds context limit",
        "Unknown selected object in conversation context",
    ),
    *_templates(
        "context_invalid",
        "analytical_validation.py",
        "Quantitative reference is outside the pinned runs",
    ),
    *_templates(
        "interrupted",
        "analytical_worker.py",
        "Organisation AI connection or access changed; the turn was stopped",
    ),
    *_templates(
        "interrupted",
        "analytical_engine.py",
        "The assistant profile changed after this question was queued; ask it again",
        "Organisation AI connection or model changed; no automatic retry",
    ),
    *_templates(
        "interrupted",
        "jobs.py",
        "Organisation AI was interrupted; no automatic retry. Submit a new turn explicitly.",
        "Live AI was interrupted; no automatic retry. Submit a new turn explicitly.",
        "Worker lease expired; retry limit reached",
    ),
    *_templates(
        "interrupted", "analytical_state.py", "Personal analytical turn is no longer active"
    ),
    *_templates("access_revoked", "analytical_state.py", "Access was revoked before completion"),
    *_templates("access_revoked", None, "403: ", prefix=True),
    *_templates("unexpected", "jobs.py", "Unexpected assistant error", prefix=True),
    *_templates(
        "unexpected",
        "analytical_state.py",
        "Private analytical trace is unavailable",
        "Private analytical trace integrity mismatch",
    ),
    # Casefile wording from before the Organisation AI rename (c685cd9d). No module writes it now,
    # and restore accepts only an ontograph-backup archive, so no restored turn can carry it.
    # These templates stay only so that existing classifications still match.
    *_templates(
        "ai_unavailable",
        None,
        "Personal AI is not part of this assistant profile",
        "Personal AI worker is offline. Start it with --personal-ai and retry.",
    ),
    *_templates("ai_unavailable", None, "Personal AI unavailable (", prefix=True),
    *_templates(
        "interrupted",
        None,
        "Personal connection or model changed; reconnect and retry",
        "Personal AI was interrupted; no automatic retry. Submit a new turn explicitly.",
    ),
)


def classify_failure(status: str, error: str | None) -> FailureCode | None:
    match status:
        case "failed":
            stored = error or ""
        case "cancelled" if error:
            stored = error
        case _:
            return None
    for template in TEMPLATES:
        if stored.startswith(template.text) if template.prefix else stored == template.text:
            return template.code
    return "unexpected"
