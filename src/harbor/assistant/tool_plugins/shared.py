from typing import Final

from harbor.analytical_tools import HANDLERS
from harbor.assistant.seams import PROMPT, TOOLS, ToolDefinition
from harbor.plugins import Config, Plugin, PluginContext

TOOL_VERSION: Final = "analytical-tools-v8"


def tool_plugin(
    name: str,
    description: str,
    *,
    pinned_scope: bool = False,
    guidance: tuple[tuple[int, str], ...] = (),
) -> Plugin:
    plugin = f"harbor/tool-{name.replace('_', '-')}"

    def apply(ctx: PluginContext, config: Config) -> None:
        ctx.get(TOOLS).add(ToolDefinition(name, TOOL_VERSION, HANDLERS[name], pinned_scope, plugin))
        prompt = ctx.get(PROMPT)
        for order, text in guidance:
            prompt.add(order, text)

    return Plugin(
        name=plugin,
        role="tool",
        description=description,
        apply=apply,
        requires=(TOOLS.name, PROMPT.name),
        version=TOOL_VERSION,
    )
