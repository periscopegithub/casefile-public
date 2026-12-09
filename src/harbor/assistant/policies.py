import re
from typing import Final

from harbor.analytical_contracts import AnalyticalToolResult, ModelAnswer
from harbor.analytical_validation import validate_answer, validate_tool_scope
from harbor.assistant import prompt_text
from harbor.assistant.seams import (
    ANSWER_VALIDATOR,
    PROMPT,
    REFERENCE_CODEC,
    TOOL_ADMIT,
    TOOL_AFTER,
    TOOL_BEFORE,
    TOOL_PREPARE,
    ToolExecution,
    TurnState,
)
from harbor.inference import InferenceUnavailable
from harbor.plugins import Config, Plugin, PluginContext

MAX_TOOL_CALLS: Final = 8
MAX_TOOL_OUTPUT_BYTES: Final = 24_000
REFERENCE_ID: Final = re.compile(r"(?:evidence|source|summary|comparison):[0-9a-f]{64}")
MARKER: Final = re.compile(r"\[\[([^\[\]]+)\]\]")


def apply_bounds(ctx: PluginContext, config: Config) -> None:
    def admit(turn: TurnState) -> None:
        if len(turn.trace.tools) >= MAX_TOOL_CALLS:
            raise InferenceUnavailable("Analytical tool-call limit reached")

    def after(execution: ToolExecution, turn: TurnState) -> None:
        if len(execution.encoded.encode()) > MAX_TOOL_OUTPUT_BYTES:
            raise InferenceUnavailable("Analytical tool output exceeds its bound")

    ctx.on(TOOL_ADMIT, admit)
    ctx.on(TOOL_AFTER, after)


def apply_scope(ctx: PluginContext, config: Config) -> None:
    def prepare(execution: ToolExecution, turn: TurnState) -> None:
        definition = turn.tools.get(execution.call.tool)
        pins = turn.context.runs
        if pins and definition and definition.pinned_scope and not execution.call.summary_id:
            execution.call = execution.call.model_copy(update={"summary_id": pins[0].summary_id})

    def before(execution: ToolExecution, turn: TurnState) -> None:
        definition = turn.tools.get(execution.call.tool)
        pinned = definition is not None and definition.pinned_scope
        validate_tool_scope(execution.call, turn.context, pinned)

    ctx.on(TOOL_PREPARE, prepare)
    ctx.on(TOOL_BEFORE, before)


class ShortHandles:
    __slots__ = ()

    def encode(self, output: AnalyticalToolResult, turn: TurnState) -> str:
        for reference in output.references:
            known = turn.references.get(reference.id)
            if known is not None and known != reference:
                raise InferenceUnavailable("Retrieved reference changed during the turn")
            turn.references[reference.id] = reference
            turn.handles.setdefault(reference.id, f"R{len(turn.handles) + 1}")
        return REFERENCE_ID.sub(
            lambda found: turn.handles.get(found[0], found[0]), output.model_dump_json()
        )

    def decode(self, answer: ModelAnswer, turn: TurnState) -> ModelAnswer:
        ids = {handle: reference_id for reference_id, handle in turn.handles.items()}

        def text(value: str) -> str:
            return MARKER.sub(lambda found: f"[[{ids.get(found[1], found[1])}]]", value)

        return answer.model_copy(
            update={
                "interpretation": text(answer.interpretation),
                "limitations": tuple(text(item) for item in answer.limitations),
                "claims": tuple(
                    claim.model_copy(
                        update={
                            "interpretation": text(claim.interpretation),
                            "reference_ids": tuple(
                                ids.get(ref, ref) for ref in claim.reference_ids
                            ),
                        }
                    )
                    for claim in answer.claims
                ),
            }
        )


def apply_handles(ctx: PluginContext, config: Config) -> None:
    ctx.provide(REFERENCE_CODEC, ShortHandles())
    ctx.get(PROMPT).add(1200, prompt_text.REFERENCE_HANDLES)


def apply_validation(ctx: PluginContext, config: Config) -> None:
    ctx.provide(ANSWER_VALIDATOR, validate_answer)
    prompt = ctx.get(PROMPT)
    prompt.add(300, prompt_text.QUANTITATIVE_RENDERING)
    prompt.add(800, prompt_text.CALCULATED_CITATIONS)
    prompt.add(1100, prompt_text.ANSWER_FORMAT)
    prompt.add(1300, prompt_text.CITATION_DISCIPLINE)


TOOL_BOUNDS = Plugin(
    name="harbor/policy-tool-bounds",
    role="policy",
    description="At most eight tool calls per turn and 24\u00a0KB of model-facing output per call.",
    apply=apply_bounds,
    mandatory=True,
)
TOOL_SCOPE = Plugin(
    name="harbor/policy-tool-scope",
    role="policy",
    description="Calculated-result tools stay inside the pinned runs and the selected "
    "comparison direction; an omitted summary falls back to the pinned one.",
    apply=apply_scope,
    mandatory=True,
)
REFERENCE_HANDLES = Plugin(
    name="harbor/policy-reference-handles",
    role="policy",
    description="Short per-turn citation handles (R1,\u00a0R2,\u00a0…) mapped back to full "
    "reference IDs before validation; a reference that changes within a turn is rejected.",
    apply=apply_handles,
    provides=(REFERENCE_CODEC.name,),
    requires=(PROMPT.name,),
    mandatory=True,
)
ANSWER_VALIDATION = Plugin(
    name="harbor/policy-answer-validation",
    role="policy",
    description="Server-validated citations, server-rendered numbers with the words-only "
    "display rule, abstention checks and rejected-citation reporting.",
    apply=apply_validation,
    provides=(ANSWER_VALIDATOR.name,),
    requires=(PROMPT.name,),
    mandatory=True,
)
