# ruff: noqa: S101

from importlib import import_module
from pathlib import Path

import pytest

from harbor.assistant.runtime import load_assistant
from harbor.assistant.seams import PROMPT, TOOLS
from harbor.assistant.timeline import case_timeline, window


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", ("", "9999-12-31", ())),
        (
            "ALPHA beta from:2025-01-01 to:2025-01-31",
            ("2025-01-01", "2025-01-31", ("alpha", "beta")),
        ),
        ("from:2025-02-30", "'from:2025-02-30' is not a YYYY-MM-DD date"),
        ("to:", "'to:' is not a YYYY-MM-DD date"),
        ("from:2025-1-4", "'from:2025-1-4' is not a YYYY-MM-DD date"),
        ("from:2025-02-01 to:2025-01-01", "'from:' is after 'to:'"),
        ("from:2025-01-01 from:2025-01-02", "'from:' is given more than once"),
        ("to:2025-01-01 to:2025-01-02", "'to:' is given more than once"),
    ],
)
def test_packaged_window_preserves_date_bounds_and_errors(
    query: str, expected: tuple[str, str, tuple[str, ...]] | str
) -> None:
    assert Path(__file__).with_name("tool.py").is_file()
    module = import_module("harbor.assistant.tool_plugins.case_timeline.tool")

    result = module.window(query)

    assert result == expected
    assert module.window is window


def test_the_default_timeline_uses_the_existing_handler_identity() -> None:
    # Given the packaged plugin
    assert Path(__file__).with_name("tool.py").is_file()
    module = import_module("harbor.assistant.tool_plugins.case_timeline.tool")

    # When the default assistant is composed
    assistant = load_assistant(())

    # Then the timeline is mounted with its existing handler, labelled "Timeline"
    assert "tool-case-timeline" not in assistant.describe()["disabled"]  # type: ignore[operator]
    assert module.PLUGIN.description.startswith("Timeline:")
    assert (1450, "tool-case-timeline", module.GUIDANCE) in assistant.ctx.get(PROMPT).sections()
    assert "the Timeline" in module.GUIDANCE
    definition = assistant.ctx.get(TOOLS).get("case_timeline")
    assert definition is not None
    assert definition.handler is module.case_timeline is case_timeline
    assert definition.version == "case-timeline-v1"
    assert definition.plugin == "harbor/tool-case-timeline"
    assert not definition.pinned_scope
