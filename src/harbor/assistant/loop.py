from harbor.analytical_engine import AnalyticalEngine
from harbor.assistant.seams import (
    ANSWER_VALIDATOR,
    CONTEXT,
    LOOP,
    NEXT_STEPS,
    PROMPT,
    REFERENCE_CODEC,
    TOOLS,
)
from harbor.plugins import Config, Plugin, PluginContext


def apply(ctx: PluginContext, config: Config) -> None:
    ctx.provide(LOOP, AnalyticalEngine)


PLUGIN = Plugin(
    name="harbor/analytical-loop",
    role="loop",
    description="The bounded Organisation AI turn: at most four model requests and 64\u00a0KB of "
    "context, with no automatic retries; tools and answers go through the mounted policies.",
    apply=apply,
    provides=(LOOP.name,),
    requires=(
        TOOLS.name,
        PROMPT.name,
        CONTEXT.name,
        ANSWER_VALIDATOR.name,
        REFERENCE_CODEC.name,
        NEXT_STEPS.name,
    ),
    mandatory=True,
)
