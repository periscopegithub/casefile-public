from harbor.assistant import prompt_text
from harbor.assistant.seams import (
    CONTEXT,
    MODES,
    PROMPT,
    TOOLS,
    ContextRegistry,
    ModeRegistry,
    PromptRegistry,
    ToolRegistry,
)
from harbor.plugins import Config, Plugin, PluginContext


def apply(ctx: PluginContext, config: Config) -> None:
    ctx.provide(MODES, ModeRegistry(ctx))
    ctx.provide(TOOLS, ToolRegistry(ctx))
    ctx.provide(CONTEXT, ContextRegistry(ctx))
    prompt = PromptRegistry(ctx)
    ctx.provide(PROMPT, prompt)
    prompt.add(100, prompt_text.CORE_RULES)
    prompt.add(700, prompt_text.CORE_UNITS)
    prompt.add(1500, prompt_text.CORE_ABSTAIN)


PLUGIN = Plugin(
    name="harbor/assistant-core",
    role="core",
    description="Registries for answer modes, tools, prompt sections and context, plus the "
    "read-only analyst rules every prompt starts from.",
    apply=apply,
    provides=(MODES.name, TOOLS.name, CONTEXT.name, PROMPT.name),
    mandatory=True,
)
