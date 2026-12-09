from dataclasses import replace
from hashlib import sha256
from typing import Final

import pytest
from test_analytical_tools_support import AnalyticalLab

from harbor.analytical_contracts import AnalyticalToolCall, AnalyticalToolResult
from harbor.analytical_tools import MAX_OUTPUT_BYTES, execute_tool, page
from harbor.schemas import Evidence

pytestmark: Final = pytest.mark.anyio
pytest_plugins: Final = ["test_analytical_tools_support"]


def test_pages_have_exact_totals_and_offsets() -> None:
    items = [AnalyticalToolResult(data={"row": index}) for index in range(23)]
    call = AnalyticalToolCall(tool="list_summaries")
    pages = [
        page(items, call.model_copy(update={"offset": offset})).data for offset in (0, 10, 20, 23)
    ]
    assert [
        (p["total"], p["offset"], p["next_offset"], len(p["items"]))
        for p in pages
        if isinstance(p, dict) and isinstance(p["items"], list)
    ] == [
        (23, 0, 10, 10),
        (23, 10, 20, 10),
        (23, 20, None, 3),
        (23, 23, None, 0),
    ]


def test_utf8_budget_shortens_page_without_losing_next_row() -> None:
    items = [AnalyticalToolResult(data={"row": index, "text": "語" * 2000}) for index in range(10)]
    result = page(items, AnalyticalToolCall(tool="list_summaries"))
    assert len(result.model_dump_json().encode("utf-8")) <= MAX_OUTPUT_BYTES
    assert isinstance(result.data, dict)
    assert result.data["total"] == 10 and result.data["next_offset"] == 3
    assert isinstance(result.data["items"], list) and len(result.data["items"]) == 3


def test_oversized_item_is_explicitly_unavailable() -> None:
    result = page(
        [AnalyticalToolResult(data="語" * 9000)], AnalyticalToolCall(tool="list_summaries")
    )
    assert isinstance(result.data, dict)
    assert result.data["error"] == "item_exceeds_output_limit" and result.data["total"] == 1
    assert not result.references


def test_offset_contract_limit_never_emits_an_unusable_cursor() -> None:
    result = page(
        [AnalyticalToolResult(data=index) for index in range(2001)],
        AnalyticalToolCall(tool="compare_summaries"),
    )
    assert isinstance(result.data, dict)
    assert result.data["error"] == "pagination_limit" and result.data["total"] == 2001
    assert result.data["next_offset"] is None and not result.references


def test_all_two_thousand_groups_are_reachable_through_valid_offsets() -> None:
    items = [AnalyticalToolResult(data=index) for index in range(2000)]
    received: list[int] = []
    offset = 0
    while True:
        result = page(items, AnalyticalToolCall(tool="compare_summaries", offset=offset))
        assert isinstance(result.data, dict) and result.data["total"] == 2000
        rows = result.data["items"]
        assert isinstance(rows, list) and len(rows) == 10
        assert len(result.model_dump_json().encode("utf-8")) <= MAX_OUTPUT_BYTES
        for row in rows:
            assert isinstance(row, int)
            received.append(row)
        next_offset = result.data["next_offset"]
        if next_offset is None:
            break
        assert isinstance(next_offset, int) and next_offset == offset + 10
        offset = next_offset
    assert received == list(range(2000))
    end = page(items, AnalyticalToolCall(tool="compare_summaries", offset=2000))
    assert isinstance(end.data, dict) and end.data["items"] == []
    assert end.data["next_offset"] is None


async def test_evidence_pages_preserve_all_exact_characters(analytical_lab: AnalyticalLab) -> None:
    content = "語\n" * 16000
    digest = sha256(content.encode()).hexdigest()
    evidence = Evidence(
        id="long",
        title="Long",
        kind="text",
        content=content,
        occurred_at="2026-09-30",
        sha256=digest,
        file_sha256=digest,
    )
    (analytical_lab.scope.settings.data_dir / "evidence" / digest).write_bytes(content.encode())
    scope = replace(
        analytical_lab.scope,
        workspace=analytical_lab.scope.workspace.model_copy(
            update={"evidence": [evidence]},
        ),
    )
    offset = 0
    quotes: list[str] = []
    while True:
        result = await execute_tool(
            scope, AnalyticalToolCall(tool="search_evidence", offset=offset)
        )
        assert len(result.model_dump_json().encode()) <= MAX_OUTPUT_BYTES
        assert isinstance(result.data, dict) and isinstance(result.data["items"], list)
        for item in result.data["items"]:
            assert isinstance(item, dict) and isinstance(item["quote"], str)
            quotes.append(item["quote"])
        next_offset = result.data["next_offset"]
        if next_offset is None:
            break
        assert isinstance(next_offset, int) and next_offset > offset
        offset = next_offset
    assert "".join(quotes) == content


async def test_evidence_search_and_provenance_reject_changed_hash(
    analytical_lab: AnalyticalLab,
) -> None:
    evidence = analytical_lab.scope.workspace.evidence[0]
    scope = replace(
        analytical_lab.scope,
        workspace=analytical_lab.scope.workspace.model_copy(
            update={"evidence": [evidence.model_copy(update={"content": "forged"})]},
        ),
    )
    result = await execute_tool(scope, AnalyticalToolCall(tool="search_evidence"))
    assert isinstance(result.data, dict) and result.data["error"] == "unavailable"
