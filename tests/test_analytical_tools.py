from typing import Final

import pytest
from sqlalchemy import event
from test_analytical_tools_support import AnalyticalLab

from harbor.analytical_contracts import AnalyticalToolCall, SourceReference, SummaryReference
from harbor.analytical_tools import execute_tool
from harbor.summary_rows import SummaryRunRow

pytest_plugins: Final = ["test_analytical_tools_support"]
pytestmark: Final = pytest.mark.anyio


async def test_inspection_uses_published_historical_value(analytical_lab: AnalyticalLab) -> None:
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="inspect_summary",
            summary_id="headcount",
            run_id="count-run",
        ),
    )
    assert isinstance(result.data, dict) and result.data["total"] == 1
    assert [
        (r.value, r.contributing_count)
        for r in result.references
        if isinstance(r, SummaryReference)
    ] == [("70", 2)]


async def test_contributions_verify_original_files(analytical_lab: AnalyticalLab) -> None:
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="contributions",
            summary_id="headcount",
            run_id="count-run",
            group_index=0,
            measure="total_age",
        ),
    )
    sources = [r for r in result.references if isinstance(r, SourceReference)]
    assert [(r.row_number, r.quote, r.locator) for r in sources] == [
        (1, "001,Ada,30\n", "CSV row 2"),
        (2, "002,Bo,40\n", "CSV row 3"),
    ]


async def test_contributions_require_an_explicitly_named_group(
    analytical_lab: AnalyticalLab,
) -> None:
    arguments = '{"tool": "contributions", "summary_id": "headcount", "run_id": "count-run"'
    implicit = await execute_tool(
        analytical_lab.scope, AnalyticalToolCall.model_validate_json(arguments + "}")
    )
    assert isinstance(implicit.data, dict) and implicit.data["error"] == "unavailable"
    assert not implicit.references
    explicit = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall.model_validate_json(arguments + ', "group_index": 0}'),
    )
    assert isinstance(explicit.data, dict) and "error" not in explicit.data
    assert any(isinstance(r, SourceReference) for r in explicit.references)


def test_group_index_guidance_names_the_inspected_group() -> None:
    schema = AnalyticalToolCall.model_json_schema()["properties"]["group_index"]
    assert "contributions" in schema["description"] and "inspect_summary" in schema["description"]


@pytest.mark.parametrize("tool", ["list_summaries", "inspect_summary", "contributions"])
async def test_reviewer_cannot_read_unpublished_runs(
    analytical_lab: AnalyticalLab,
    tool: str,
) -> None:
    row = analytical_lab.database.get(SummaryRunRow, "count-run")
    assert row is not None
    run = analytical_lab.archive.summary_runs[0].run
    row.payload_json = run.model_copy(update={"status": "ready"}).model_dump_json()
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall.model_validate(
            {
                "tool": tool,
                "summary_id": "headcount",
                "run_id": "count-run",
                "group_index": 0,
            }
        ),
    )
    assert isinstance(result.data, dict)
    assert result.references == ()
    assert (
        result.data.get("total") == 0
        if tool == "list_summaries"
        else result.data.get("error") == "unavailable"
    )


@pytest.mark.parametrize("fault", ["value", "quote", "file", "manifest", "definition"])
async def test_tamper_denied_without_content(analytical_lab: AnalyticalLab, fault: str) -> None:
    row = analytical_lab.database.get(SummaryRunRow, "count-run")
    assert row is not None
    run = analytical_lab.archive.summary_runs[0].run
    assert run.result is not None
    if fault == "value":
        result = run.result.model_copy(update={"input_rows": 999})
        run = run.model_copy(update={"result": result})
    elif fault == "quote":
        source = run.source_rows[0]
        source = source.model_copy(
            update={"source": source.source.model_copy(update={"quote": "forged"})}
        )
        run = run.model_copy(update={"source_rows": (source, *run.source_rows[1:])})
    elif fault == "file":
        (
            analytical_lab.scope.settings.data_dir
            / "evidence"
            / run.source_rows[0].source.source_sha256
        ).write_bytes(b"forged")
    elif fault == "manifest":
        run = run.model_copy(update={"manifest_sha256": "0" * 64})
    elif fault == "definition":
        run = run.model_copy(update={"definition_sha256": "0" * 64})
    row.payload_json = run.model_dump_json()
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="contributions",
            summary_id="headcount",
            run_id="count-run",
            group_index=0,
        ),
    )
    assert isinstance(result.data, dict) and result.data["error"] == "unavailable"
    assert not result.references and "forged" not in result.model_dump_json()


async def test_object_provenance_and_unknown_id(analytical_lab: AnalyticalLab) -> None:
    ontology = analytical_lab.scope.workspace.ontology
    assert ontology is not None
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="inspect_object",
            object_id=ontology.objects[0].id,
        ),
    )
    assert isinstance(result.data, dict) and result.data["total"] == 3
    assert result.references
    unknown = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="inspect_object",
            object_id="unknown",
        ),
    )
    assert isinstance(unknown.data, dict) and unknown.data["error"] == "unavailable"


async def test_read_tools_issue_only_selects(analytical_lab: AnalyticalLab) -> None:
    statements: list[str] = []
    connection = analytical_lab.database.connection()
    event.listen(
        connection,
        "before_cursor_execute",
        lambda conn, cursor, statement, params, context, many: statements.append(statement),
    )
    for tool in ("list_summaries", "inspect_summary", "contributions"):
        await execute_tool(
            analytical_lab.scope,
            AnalyticalToolCall.model_validate(
                {
                    "tool": tool,
                    "summary_id": "headcount",
                    "run_id": "count-run",
                    "group_index": 0,
                }
            ),
        )
    assert statements and all(s.lstrip().upper().startswith("SELECT") for s in statements)
