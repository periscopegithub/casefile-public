# ruff: noqa: S101

from importlib import import_module
from pathlib import Path

from harbor.analytical_tools import HANDLERS
from harbor.assistant import prompt_text
from harbor.assistant.seams import PROMPT, TOOLS, PromptRegistry, ToolDefinition, ToolRegistry
from harbor.plugins import Context, Plugin, PluginContext


def test_plugin_registers_the_unchanged_handler_scope_and_guidance() -> None:
    assert Path(__file__).with_name("tool.py").is_file()
    plugin = import_module("harbor.assistant.tool_plugins.inspect_summary.tool").PLUGIN
    assert isinstance(plugin, Plugin)
    ctx = Context()
    view = PluginContext(ctx)
    with ctx.scope("registries", mandatory=True):
        ctx.provide(TOOLS, ToolRegistry(view))
        ctx.provide(PROMPT, PromptRegistry(view))

    with ctx.scope("tool-inspect-summary", mandatory=False):
        plugin.apply(view, {})

    assert ctx.get(TOOLS).names() == ("inspect_summary",)
    assert ctx.get(TOOLS).get("inspect_summary") == ToolDefinition(
        "inspect_summary",
        "analytical-tools-v8",
        HANDLERS["inspect_summary"],
        True,
        "harbor/tool-inspect-summary",
    )
    assert ctx.get(PROMPT).sections() == (
        (1000, "tool-inspect-summary", prompt_text.SUMMARY_CONTEXT_FACTS),
    )
