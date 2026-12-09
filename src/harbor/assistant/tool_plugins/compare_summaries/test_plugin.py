# ruff: noqa: S101

from importlib import import_module
from pathlib import Path

from harbor.analytical_tools import HANDLERS
from harbor.assistant import prompt_text
from harbor.assistant.seams import PROMPT, TOOLS, PromptRegistry, ToolDefinition, ToolRegistry
from harbor.plugins import Context, Plugin, PluginContext


def test_plugin_registers_the_unchanged_handler_scope_and_guidance() -> None:
    assert Path(__file__).with_name("tool.py").is_file()
    plugin = import_module("harbor.assistant.tool_plugins.compare_summaries.tool").PLUGIN
    assert isinstance(plugin, Plugin)
    ctx = Context()
    view = PluginContext(ctx)
    with ctx.scope("registries", mandatory=True):
        ctx.provide(TOOLS, ToolRegistry(view))
        ctx.provide(PROMPT, PromptRegistry(view))

    with ctx.scope("tool-compare-summaries", mandatory=False):
        plugin.apply(view, {})

    assert ctx.get(TOOLS).names() == ("compare_summaries",)
    assert ctx.get(TOOLS).get("compare_summaries") == ToolDefinition(
        "compare_summaries",
        "analytical-tools-v8",
        HANDLERS["compare_summaries"],
        True,
        "harbor/tool-compare-summaries",
    )
    assert ctx.get(PROMPT).sections() == (
        (500, "tool-compare-summaries", prompt_text.COMPARE_DIRECTION),
    )
