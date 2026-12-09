from pydantic import JsonValue

from harbor.analytical_contracts import AnalyticalToolCall
from harbor.analytical_references import published
from harbor.assistant import prompt_text
from harbor.assistant.seams import CONTEXT, PROMPT, TurnInputs
from harbor.chat_records import job_context
from harbor.plugins import Config, Plugin, PluginContext
from harbor.view_context import member_for, render, resolve


async def pinned_context(inputs: TurnInputs) -> JsonValue:
    return inputs.trace.context.model_dump()


async def pinned_publications(inputs: TurnInputs) -> JsonValue:
    publications: list[JsonValue] = []
    for label, reference in zip(("A", "B"), inputs.trace.context.runs, strict=False):
        pinned, definition = await published(
            inputs.scope,
            AnalyticalToolCall(
                tool="inspect_summary",
                summary_id=reference.summary_id,
                run_id=reference.run_id,
            ),
        )
        inputs.measures.update(dict.fromkeys(m.name for m in definition.measures))
        publications.append(
            {
                "selection_label": label,
                "summary_id": pinned.summary_id,
                "run_id": pinned.id,
                "published_at": pinned.reviewed_at,
                "input_revision_id": pinned.input_revision_id,
            }
        )
    return publications


def apply_pinned(ctx: PluginContext, config: Config) -> None:
    registry = ctx.get(CONTEXT)
    registry.add(200, "pinned_context", pinned_context)
    registry.add(300, "pinned_publications", pinned_publications)
    prompt = ctx.get(PROMPT)
    prompt.add(200, prompt_text.PINNED_RUNS)
    prompt.add(900, prompt_text.PINNED_MISSING_DATA)


def apply_history(ctx: PluginContext, config: Config) -> None:
    limit = int(config.get("turns", 100))
    if not 1 <= limit <= 100:
        raise ValueError("conversation-history turns must be between 1 and 100")

    async def history(inputs: TurnInputs) -> JsonValue:
        context = await job_context(inputs.session, inputs.job, limit=limit)
        return context.prepare(inputs.workspace).model_dump()

    ctx.get(CONTEXT).add(400, "untrusted_conversation_context", history)


def apply_current_view(ctx: PluginContext, config: Config) -> None:
    async def current_view(inputs: TurnInputs) -> JsonValue:
        member = await member_for(inputs.session, inputs.job.user_id)
        resolved = await resolve(inputs.session, member, inputs.trace.view)
        inputs.view = resolved
        if resolved.view is None:
            return None
        inputs.view_text = render(resolved)
        return inputs.view_text

    ctx.get(CONTEXT).add(500, "untrusted_current_view", current_view)
    ctx.get(PROMPT).add(150, prompt_text.CURRENT_VIEW)


PINNED_RUNS = Plugin(
    name="harbor/context-pinned-runs",
    role="context",
    description="The pinned published runs with verified timestamps and selection labels.",
    apply=apply_pinned,
    requires=(CONTEXT.name, PROMPT.name),
)
CONVERSATION_HISTORY = Plugin(
    name="harbor/context-conversation-history",
    role="context",
    description="Earlier turns of the conversation as untrusted context, with citations masked "
    "and the opening and latest comparison turns kept.",
    apply=apply_history,
    requires=(CONTEXT.name,),
)
CURRENT_VIEW = Plugin(
    name="harbor/context-current-view",
    role="context",
    description="What the asker's screen shows, resolved for the asker: hidden ids dropped, "
    "names, types and the actions available there, as untrusted context.",
    apply=apply_current_view,
    requires=(CONTEXT.name, PROMPT.name),
)
