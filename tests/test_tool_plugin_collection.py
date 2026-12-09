from pathlib import Path
from typing import Final

import pytest

pytest_plugins: Final = ("pytester",)


def test_plain_pytest_collects_each_tool_plugins_tests(pytester: pytest.Pytester) -> None:
    app = Path(__file__).resolve().parents[1]
    plugin_tests = sorted((app / "src/harbor/assistant/tool_plugins").glob("*/test_plugin.py"))
    assert plugin_tests
    pytester.makepyprojecttoml((app / "pyproject.toml").read_text())
    ordinary = pytester.mkdir("tests") / "test_ordinary.py"
    ordinary.write_text("def test_ordinary():\n    pass\n")
    for source in plugin_tests:
        target = pytester.path / source.relative_to(app)
        target.parent.mkdir(parents=True)
        target.with_name("__init__.py").touch()
        target.write_text("def test_plugin_is_collected():\n    pass\n")

    result = pytester.runpytest("--collect-only", "-o", "addopts=", "-q")

    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(
        ["tests/test_ordinary.py::test_ordinary"]
        + [f"{source.relative_to(app)}::test_plugin_is_collected" for source in plugin_tests]
    )
