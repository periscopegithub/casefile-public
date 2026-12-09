import json
from hashlib import sha256
from pathlib import Path
from typing import Any, Final

import pytest
from typer.testing import CliRunner

from harbor import cli
from harbor.analytical_contracts import AnalyticalContext
from harbor.analytical_engine import read_graph_tool
from harbor.assistant.runtime import (
    ACCEPTED_FINGERPRINT,
    ACCEPTED_PROMPT_SHA256,
    ACCEPTED_PROMPT_VERSION,
    PROFILES,
    load_assistant,
)
from harbor.assistant.seams import CONTEXT, PROMPT, TOOLS
from harbor.config import Settings

ROOT: Final = Path(__file__).parents[1]
GOLDEN: Final = Path(__file__).with_name("fixtures") / "ontograph-copilot-v1"
TOOL_NAMES: Final = (
    "search_evidence",
    "inspect_object",
    "list_summaries",
    "inspect_summary",
    "contributions",
    "compare_summaries",
    "case_timeline",
    "query_objects",
    "analyze_path",
    "compare_objects",
    "suggest_graph_view",
)
SECTIONS: Final = (
    (100, "assistant-core"),
    (150, "context-current-view"),
    (200, "context-pinned-runs"),
    (300, "policy-answer-validation"),
    (400, "tool-contributions"),
    (500, "tool-compare-summaries"),
    (600, "tool-contributions"),
    (700, "assistant-core"),
    (800, "policy-answer-validation"),
    (900, "context-pinned-runs"),
    (1000, "tool-inspect-summary"),
    (1100, "policy-answer-validation"),
    (1200, "policy-reference-handles"),
    (1300, "policy-answer-validation"),
    (1350, "policy-next-steps"),
    (1400, "tool-search-evidence"),
    (1450, "tool-case-timeline"),
    (1460, "tool-query-objects"),
    (1470, "tool-analyze-path"),
    (1480, "tool-compare-objects"),
    (1490, "tool-suggest-graph-view"),
    (1500, "assistant-core"),
)
GRAPH_FIELDS: Final = (
    "object_set",
    "other_object_id",
    "max_hops",
    "follow_direction",
    "object_ids",
)
PROFILE_VARIABLES: Final = (
    "HARBOR_ASSISTANT_PROFILE",
    "HARBOR_ASSISTANT_PROFILE_PATCH",
    "HARBOR_ASSISTANT_PROFILE_OVERLAY",
)


def pins() -> dict[str, str]:
    return json.loads((GOLDEN / "pins.json").read_text(encoding="utf-8"))


def golden_instructions() -> str:
    return (GOLDEN / "instructions.txt").read_bytes().decode("utf-8")


def test_the_default_assistant_is_ontograph_copilot_v1() -> None:
    # Given the default assistant
    assistant = load_assistant(())

    # Then it is the accepted co-pilot prompt, with the reviewed pins
    pinned = pins()
    assert assistant.prompt_version == ACCEPTED_PROMPT_VERSION == "ontograph-copilot-v1"
    assert assistant.prompt_sha256 == ACCEPTED_PROMPT_SHA256 == pinned["prompt_sha256"]
    assert assistant.fingerprint == ACCEPTED_FINGERPRINT == pinned["fingerprint"]
    assert assistant.system_prompt_sha256 == pinned["system_prompt_sha256"]


def test_the_instructions_match_the_golden_text() -> None:
    # Given the golden text written from the contract
    golden = golden_instructions()

    # Then the default instructions are that text, and its digest is the accepted one
    assert load_assistant(()).instructions == golden
    assert sha256((GOLDEN / "instructions.txt").read_bytes()).hexdigest() == ACCEPTED_PROMPT_SHA256


def test_the_prompt_sections_have_their_orders_and_owners() -> None:
    # Given the default assistant's prompt sections
    sections = load_assistant(()).ctx.get(PROMPT).sections()

    # Then they are the 22 sections in order, each owned by its row
    assert tuple((order, owner) for order, owner, _ in sections) == SECTIONS


def test_read_graph_is_the_model_function_and_its_schema_is_pinned() -> None:
    # Given the model function built for every default tool
    tool = read_graph_tool(AnalyticalContext(), (), TOOL_NAMES)
    dumped: dict[str, Any] = tool.model_dump(mode="json")

    # Then it is read_graph, described as Ontograph data, with the pinned schema
    assert dumped == json.loads((GOLDEN / "read_graph.json").read_text(encoding="utf-8"))
    assert (tool.name, tool.description) == ("read_graph", "Read authorized Ontograph data.")
    properties = dumped["parameters"]["properties"]
    assert properties["tool"]["enum"] == list(TOOL_NAMES)
    assert all(field in properties for field in GRAPH_FIELDS)


def test_the_default_profile_mounts_the_five_tools_and_the_new_rows() -> None:
    # Given the default assistant
    assistant = load_assistant(())
    described = assistant.describe()
    listed = described["plugins"]
    assert isinstance(listed, list)
    plugins = {str(p["id"]): p for p in listed if isinstance(p, dict)}

    # Then every tool is mounted, nothing is disabled and the view is a context key
    assert tuple(assistant.ctx.get(TOOLS).names()) == TOOL_NAMES
    assert described["disabled"] == []
    assert tuple(assistant.ctx.get(CONTEXT).keys()) == (
        "pinned_context",
        "pinned_publications",
        "untrusted_conversation_context",
        "untrusted_current_view",
    )
    # And the next-steps policy is mandatory while the view row is optional
    assert plugins["policy-next-steps"]["mandatory"] is True
    assert plugins["policy-next-steps"]["plugin"] == "harbor/policy-next-steps"
    assert plugins["context-current-view"]["mandatory"] is False
    assert plugins["context-current-view"]["plugin"] == "harbor/context-current-view"


def test_the_cli_prompt_output_hashes_to_the_pinned_value(monkeypatch: pytest.MonkeyPatch) -> None:
    # Given no dotenv file and no profile variable
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for variable in PROFILE_VARIABLES:
        monkeypatch.delenv(variable, raising=False)
    assistant = load_assistant(())

    # When the prompt is printed
    result = CliRunner().invoke(cli.app, ["assistant", "prompt"])

    # Then it hashes to the pinned value and holds the version, the digests and the text
    assert result.exit_code == 0, result.output
    assert sha256(result.stdout.encode()).hexdigest() == pins()["cli_sha256"]
    assert result.stdout == (
        "prompt_version: ontograph-copilot-v1\n"
        f"instructions_sha256: {assistant.prompt_sha256}\n"
        f"instructions_with_schema_sha256: {assistant.system_prompt_sha256}\n"
        f"{golden_instructions()}\n"
    )


def test_no_profile_patch_file_remains() -> None:
    # Then the deleted patches and the graph-tools QA profile are gone
    assert not (PROFILES / "patches").exists()
    assert not (ROOT / "tests/qa_profiles/scripted-graph-tools.yml").exists()


def test_the_prompt_says_read_graph_and_ontograph_data_only() -> None:
    # Given the default system prompt
    prompt = load_assistant(()).system_prompt()

    # Then it names read_graph and Ontograph data, never read_case or case data
    assert "read_case" not in prompt and "case data" not in prompt
    assert "read_graph" in prompt and "Ontograph data" in prompt
