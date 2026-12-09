from dataclasses import fields
from typing import Final

from pydantic import ValidationError

from harbor.analytical_contracts import EvidenceReference, ModelAnswer, NextStep
from harbor.analytical_validation import numerals_allowed
from harbor.assistant import prompt_text
from harbor.assistant.seams import NEXT_STEPS, PROMPT, TOOL_AFTER, ToolExecution, TurnState
from harbor.assistant.ui_actions import (
    ACTIONS,
    RecordIds,
    available_actions,
    named_records,
    step_records,
)
from harbor.plugins import Config, Plugin, PluginContext

NAME: Final = "harbor/policy-next-steps"


def kept_step(
    step: NextStep, available: tuple[str, ...], allowed: RecordIds, turn: TurnState
) -> NextStep | None:
    action = ACTIONS.get(step.action)
    if action is None or action.id not in available:
        return None
    try:
        params = action.params.model_validate(step.params)
    except ValidationError:
        return None
    named = step_records(step)
    if any(not getattr(named, f.name) <= getattr(allowed, f.name) for f in fields(RecordIds)):
        return None
    if "[[" in step.label or not numerals_allowed(step.label, turn.numerals):
        return None
    return step.model_copy(update={"params": params.model_dump(mode="json", exclude_none=True)})


def filter_steps(answer: ModelAnswer, turn: TurnState) -> tuple[ModelAnswer, int]:
    resolved = turn.view
    available = (
        resolved.available_actions if resolved is not None else available_actions(None, turn.member)
    )
    allowed = (resolved.ids if resolved is not None else RecordIds()) | turn.retrieved
    kept = tuple(
        step
        for step in (kept_step(s, available, allowed, turn) for s in answer.next_steps)
        if step is not None
    )
    return answer.model_copy(update={"next_steps": kept}), len(answer.next_steps) - len(kept)


def retrieved(execution: ToolExecution, turn: TurnState) -> None:
    output = execution.output
    if output is None:
        return
    evidence = frozenset(
        r.evidence_id for r in output.references if isinstance(r, EvidenceReference)
    )
    turn.retrieved = turn.retrieved | named_records(output.data) | RecordIds(evidence=evidence)


def apply(ctx: PluginContext, config: Config) -> None:
    ctx.provide(NEXT_STEPS, filter_steps)
    ctx.on(TOOL_AFTER, retrieved)
    ctx.get(PROMPT).add(1350, prompt_text.NEXT_STEPS)


PLUGIN = Plugin(
    name=NAME,
    role="policy",
    description="Next steps the user can click: only actions available on the asker's view, "
    "valid params and ids from the view or this turn's tool results; anything else is dropped "
    "and counted.",
    apply=apply,
    provides=(NEXT_STEPS.name,),
    requires=(PROMPT.name,),
    mandatory=True,
)
