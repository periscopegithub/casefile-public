from pathlib import Path
from typing import Final

import pytest

pytest_plugins: Final = ("pytester",)

CONFTEST: Final = Path(__file__).with_name("conftest.py")
PROBE: Final = "def test_probe():\n    pass\n\n\ndef test_probe_sibling():\n    pass\n"
PARAMETRIZED: Final = (
    "import pytest\n\n\n"
    '@pytest.mark.parametrize("value", ["a", "b", "c"])\n'
    "def test_param(value):\n    pass\n"
)
NO_LONGER_IMPORTS: Final = (
    'raise ImportError("removed by the overhaul")\n\n\ndef test_removed():\n    pass\n'
)


@pytest.fixture
def suite(pytester: pytest.Pytester) -> pytest.Pytester:
    # Given the app's testpaths and a copy of the real tests/conftest.py beside a probe module
    pytester.makepyprojecttoml(
        '[tool.pytest.ini_options]\ntestpaths = ["tests", "src/harbor/assistant/tool_plugins"]\n'
    )
    tests = pytester.mkdir("tests")
    (tests / "conftest.py").write_text(CONFTEST.read_text())
    (tests / "test_probe.py").write_text(PROBE)
    return pytester


def quarantine(suite: pytest.Pytester, *lines: str) -> None:
    (suite.path / "tests" / "quarantine.txt").write_text("".join(f"{line}\n" for line in lines))


def test_a_node_id_entry_skips_that_test_alone(suite: pytest.Pytester) -> None:
    # Given the probe's node id in the quarantine
    quarantine(suite, "tests/test_probe.py::test_probe  # task 99: probe")

    # When the suite runs
    result = suite.runpytest("-v", "-rs")

    # Then the probe is skipped with its task, and its sibling (same name prefix) still passes
    result.assert_outcomes(passed=1, skipped=1)
    result.stdout.fnmatch_lines(
        [
            "tests/test_probe.py::test_probe SKIPPED (quarantined by task 99)*",
            "tests/test_probe.py::test_probe_sibling PASSED*",
            "SKIPPED [[]1[]] tests/test_probe.py*: quarantined by task 99",
        ]
    )


@pytest.mark.parametrize(
    "path",
    ["tests/test_removed.py", "src/harbor/assistant/tool_plugins/probe/test_plugin.py"],
    ids=["tests", "tool-plugin"],
)
def test_a_file_entry_keeps_a_module_that_no_longer_imports_out_of_collection(
    suite: pytest.Pytester, path: str
) -> None:
    # Given a test module that raises ImportError at import time, listed by its path
    module = suite.path / path
    module.parent.mkdir(parents=True, exist_ok=True)
    module.write_text(NO_LONGER_IMPORTS)
    quarantine(suite, f"{path}  # task 99: imports a removed module")

    # When the suite runs
    result = suite.runpytest("-v")

    # Then the module is never imported or collected, and the rest of the suite passes
    assert result.ret == pytest.ExitCode.OK
    result.assert_outcomes(passed=2)
    result.stdout.no_fnmatch_line("*test_removed*")


@pytest.mark.parametrize(
    "lines",
    [
        (),
        (
            "# Quarantine header",
            "",
            "   ",
            "# tests/test_probe.py::test_probe  # task 99: commented out",
        ),
    ],
    ids=["empty", "header-only"],
)
def test_an_empty_or_header_only_file_changes_nothing(
    suite: pytest.Pytester, lines: tuple[str, ...]
) -> None:
    # Given a quarantine with no entries
    quarantine(suite, *lines)

    # When the suite runs
    result = suite.runpytest("-rs")

    # Then every test runs and none is skipped
    assert result.ret == pytest.ExitCode.OK
    result.assert_outcomes(passed=2)


def test_a_base_node_id_skips_every_parameter(suite: pytest.Pytester) -> None:
    # Given a parametrized test listed by its node id without parameters
    (suite.path / "tests" / "test_params.py").write_text(PARAMETRIZED)
    quarantine(suite, "tests/test_params.py::test_param  # task 99: probe")

    # When the suite runs
    result = suite.runpytest("-v", "-rs")

    # Then each parameter is skipped and the other tests still pass
    result.assert_outcomes(passed=2, skipped=3)
    result.stdout.fnmatch_lines(
        [
            f"tests/test_params.py::test_param[[]{value}[]] SKIPPED (quarantined by task 99)*"
            for value in "abc"
        ]
        + ["SKIPPED [[]3[]] tests/test_params.py*: quarantined by task 99"]
    )


@pytest.mark.parametrize(
    "line",
    [
        "tests/test_probe.py::test_probe",
        "tests/test_probe.py",
        "tests/test_probe.py::test_probe  # probe",
        "tests/test_probe.py::test_probe  # task 99:",
        "tests/test_probe.py::test_probe  # task: probe",
    ],
    ids=["node-id-alone", "path-alone", "no-task", "no-reason", "no-task-number"],
)
def test_an_entry_without_its_task_and_reason_is_a_usage_error(
    suite: pytest.Pytester, line: str
) -> None:
    # Given an entry without "  # task N: reason", on the line after a header
    quarantine(suite, "# Quarantine header", line)

    # When the suite starts
    result = suite.runpytest()

    # Then pytest stops with a usage error that names the file, the line and the entry
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"ERROR: *quarantine.txt:2: *{line}*task N: reason*"])
