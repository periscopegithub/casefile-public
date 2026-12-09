# ruff: noqa: S101

from importlib import import_module
from pathlib import Path

from harbor.assistant.runtime import load_assistant
from harbor.assistant.seams import PROMPT, TOOLS


def test_query_objects_is_on_by_default() -> None:
    # Given the packaged plugin
    assert Path(__file__).with_name("tool.py").is_file()
    module = import_module("harbor.assistant.tool_plugins.query_objects.tool")

    # When the default assistant is composed
    assistant = load_assistant(())

    # Then the tool and its guidance are mounted, and no row is disabled for it
    assert "tool-query-objects" not in assistant.describe()["disabled"]  # type: ignore[operator]
    definition = assistant.ctx.get(TOOLS).get("query_objects")
    assert definition is not None
    assert definition.handler is module.query_objects
    assert definition.version == "query-objects-v1"
    assert definition.plugin == "harbor/tool-query-objects"
    assert not definition.pinned_scope
    assert (1460, "tool-query-objects", module.GUIDANCE) in assistant.ctx.get(PROMPT).sections()
    assert module.GUIDANCE in assistant.system_prompt()
    assert "Ontograph data" in module.GUIDANCE and "case data" not in module.GUIDANCE
