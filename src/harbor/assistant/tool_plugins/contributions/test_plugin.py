# ruff: noqa: S101

from importlib import import_module
from pathlib import Path

from harbor.analytical_tools import HANDLERS
from harbor.assistant import prompt_text
from harbor.assistant.seams import PROMPT, TOOLS, PromptRegistry, ToolDefinition, ToolRegistry
from harbor.plugins import Context, Plugin, PluginContext


def test_plugin_registers_the_unchanged_handler_scope_and_guidance() -> None:
    assert Path(__file__).with_name("tool.py").is_file()
    plugin = import_module("harbor.assistant.tool_plugins.contributions.tool").PLUGIN
    assert isinstance(plugin, Plugin)
    ctx = Context()
    view = PluginContext(ctx)
    with ctx.scope("registries", mandatory=True):
        ctx.provide(TOOLS, ToolRegistry(view))
        ctx.provide(PROMPT, PromptRegistry(view))

    with ctx.scope("tool-contributions", mandatory=False):
        plugin.apply(view, {})

    assert ctx.get(TOOLS).names() == ("contributions",)
    assert ctx.get(TOOLS).get("contributions") == ToolDefinition(
        "contributions",
        "analytical-tools-v8",
        HANDLERS["contributions"],
        True,
        "harbor/tool-contributions",
    )
    assert ctx.get(PROMPT).sections() == (
        (400, "tool-contributions", prompt_text.CONTRIBUTIONS_GROUP),
        (600, "tool-contributions", prompt_text.CONTRIBUTIONS_BEFORE_EXPLAINING),
    )
