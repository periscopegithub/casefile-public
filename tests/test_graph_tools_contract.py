import json
from typing import Any

import pytest
from pydantic import ValidationError

from harbor.analytical_contracts import AnalyticalContext, AnalyticalToolCall, AnalyticalTrace
from harbor.analytical_validation import DEFAULT_TOOLS, tool_parameters

CALL_DUMP = (
    '{"tool":"inspect_object","query":"","object_id":"x","summary_id":"","run_id":"",'
    '"other_run_id":"","group_index":0,"measure":"","offset":0,"object_set":""}'
)
STORED_TRACE = (
    '{"run_id":"run-1","user_id":"investigator","model":"test-model",'
    '"reasoning":null,"context":{"runs":[{"summary_id":"S","run_id":"R"}]},'
    '"prompt_version":"personal-analyst-v13","tools":[{"sequence":1,'
    '"call":{"tool":"contributions","query":"","object_id":"","summary_id":"S","run_id":"R",'
    '"other_run_id":"","group_index":0,"measure":"","offset":0,"object_set":""},'
    '"output_sha256":"0000000000000000000000000000000000000000000000000000000000000000",'
    '"reference_ids":["source:0000000000000000000000000000000000000000000000000000000000000000"],'
    '"tool_version":"analytical-tools-v1","outcome":"completed",'
    '"plugin":"harbor/tool-contributions","refusal":null},{"sequence":2,'
    '"call":{"tool":"query_objects","query":"","object_id":"","summary_id":"","run_id":"",'
    '"other_run_id":"","group_index":0,"measure":"","offset":25,'
    '"object_set":"{\\"kind\\":\\"base\\",\\"types\\":[\\"person\\"]}"},'
    '"output_sha256":"1111111111111111111111111111111111111111111111111111111111111111",'
    '"reference_ids":[],"tool_version":"query-objects-v1","outcome":"completed",'
    '"plugin":"harbor/tool-query-objects","refusal":null},{"sequence":3,'
    '"call":{"tool":"inspect_object","query":"","object_id":"person-1","summary_id":"",'
    '"run_id":"","other_run_id":"","group_index":0,"measure":"","offset":0,"object_set":""},'
    '"output_sha256":"2222222222222222222222222222222222222222222222222222222222222222",'
    '"reference_ids":["evidence:1"],"tool_version":"analytical-tools-v1","outcome":"failed",'
    '"plugin":null,"refusal":"Tool is disabled in this profile"}],"usage":[{"request":1,'
    '"input_tokens":10,"output_tokens":5,"total_tokens":15}],"dispatches":1,'
    '"outcome":"completed","connection_generation":"test-generation","provider":null}'
)
GRAPH_FIELDS = frozenset({"other_object_id", "max_hops", "follow_direction", "object_ids"})


def ids(count: int, length: int = 8) -> list[str]:
    return [f"{index:0{length}d}" for index in range(count)]


def test_a_call_that_leaves_the_graph_fields_at_their_defaults_dumps_as_before() -> None:
    call = AnalyticalToolCall(tool="inspect_object", object_id="x")
    assert call.model_dump_json() == CALL_DUMP
    assert GRAPH_FIELDS.isdisjoint(call.model_dump())


def test_a_stored_trace_writes_out_identically() -> None:
    # Given a trace stored before the graph-tool fields existed,
    trace = AnalyticalTrace.model_validate_json(STORED_TRACE)
    # Then every call reads the new fields as their defaults and writes nothing new back.
    assert all(step.call.max_hops == 0 and step.call.object_ids == () for step in trace.tools)
    assert trace.model_dump_json() == STORED_TRACE


def test_graph_fields_are_written_once_they_are_set() -> None:
    call = AnalyticalToolCall(
        tool="analyze_path", object_id="a", other_object_id="b", max_hops=2, follow_direction=True
    )
    dumped = json.loads(call.model_dump_json())
    assert {key: dumped[key] for key in GRAPH_FIELDS & dumped.keys()} == {
        "other_object_id": "b",
        "max_hops": 2,
        "follow_direction": True,
    }
    assert AnalyticalToolCall.model_validate_json(call.model_dump_json()) == call
    shown = AnalyticalToolCall(tool="suggest_graph_view", object_ids=("a", "b"))
    assert json.loads(shown.model_dump_json())["object_ids"] == ["a", "b"]


@pytest.mark.parametrize(
    ("mounted", "shown"),
    [
        ((), set()),
        (("case_timeline", "query_objects"), set()),
        (("analyze_path",), {"other_object_id", "max_hops", "follow_direction"}),
        (("compare_objects",), {"other_object_id"}),
        (("suggest_graph_view",), {"object_ids"}),
        (("analyze_path", "compare_objects", "suggest_graph_view"), set(GRAPH_FIELDS)),
    ],
)
def test_graph_fields_reach_read_graph_only_when_their_tool_is_mounted(
    mounted: tuple[str, ...], shown: set[str]
) -> None:
    properties = tool_parameters(AnalyticalContext(), (), DEFAULT_TOOLS + mounted)["properties"]
    assert isinstance(properties, dict)
    assert GRAPH_FIELDS & properties.keys() == shown


@pytest.mark.parametrize(
    "fields",
    [
        {"max_hops": 9},
        {"max_hops": 99},
        {"object_ids": ids(11)},
        {"object_ids": ids(50, length=80)},
        {"other_object_id": "o" * 80},
    ],
)
def test_the_contract_accepts_values_that_only_the_tool_handlers_refuse(
    fields: dict[str, Any],
) -> None:
    call = AnalyticalToolCall.model_validate({"tool": "analyze_path", **fields})
    assert call.model_dump(include=set(fields)) == {
        key: tuple(value) if isinstance(value, list) else value for key, value in fields.items()
    }


@pytest.mark.parametrize(
    "fields",
    [
        {"max_hops": 100},
        {"max_hops": -1},
        {"object_ids": ids(51)},
        {"object_ids": [""]},
        {"object_ids": ["o" * 81]},
        {"other_object_id": "o" * 81},
    ],
)
def test_values_beyond_the_contract_limits_are_rejected(fields: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        AnalyticalToolCall.model_validate({"tool": "analyze_path", **fields})
