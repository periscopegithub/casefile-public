from dataclasses import replace
from hashlib import sha256
from typing import Final

import pytest
from test_analytical_tools_support import AnalyticalLab

from harbor.analytical_contracts import AnalyticalToolCall
from harbor.analytical_tools import execute_tool
from harbor.dataset_records import IngestionSession
from harbor.schemas import Evidence

pytest_plugins: Final = ["test_analytical_tools_support"]
pytestmark: Final = pytest.mark.anyio


def scoped(lab: AnalyticalLab, *items: tuple[str, str, str]) -> IngestionSession:
    evidence = []
    for identifier, title, content in items:
        digest = sha256(content.encode()).hexdigest()
        (lab.scope.settings.data_dir / "evidence" / digest).write_bytes(content.encode())
        evidence.append(
            Evidence(
                id=identifier,
                title=title,
                kind="text",
                content=content,
                occurred_at="2025-01-14",
                sha256=digest,
                file_sha256=digest,
            )
        )
    return replace(
        lab.scope, workspace=lab.scope.workspace.model_copy(update={"evidence": evidence})
    )


async def found(scope: IngestionSession, query: str) -> list[tuple[str, list[str]]]:
    result = await execute_tool(scope, AnalyticalToolCall(tool="search_evidence", query=query))
    assert isinstance(result.data, dict) and isinstance(result.data["items"], list)
    return [
        (item["evidence_id"], item.get("matched_terms", []))
        for item in result.data["items"]
        if isinstance(item, dict)
    ]


SHIPMENT: Final = (
    ("E001", "Shipment manifest HL-104", "The signed manifest lists 120 crates for HL-104."),
    ("E002", "Receiving register", "The receiving quantity was 92 crates for HL-104."),
    ("E003", "Consulting letter", "A compliance review was contracted."),
)


async def test_question_wording_finds_evidence_by_terms(analytical_lab: AnalyticalLab) -> None:
    scope = scoped(analytical_lab, *SHIPMENT)
    assert await found(scope, "Why do shipment quantities disagree?") == [
        ("E001", ["shipment"]),
        ("E002", ["quantity"]),
    ]


async def test_rarer_and_more_matching_terms_rank_first(analytical_lab: AnalyticalLab) -> None:
    scope = scoped(
        analytical_lab,
        ("E001", "Invoice", "Aster Harbor invoice for consulting."),
        ("E002", "Payroll", "Aster Harbor payroll for January."),
        ("E003", "Manifest", "Aster Harbor shipment of crates."),
    )
    assert [identifier for identifier, _ in await found(scope, "Harbor shipment crates")] == [
        "E003",
        "E001",
        "E002",
    ]


async def test_evidence_identifier_is_searchable(analytical_lab: AnalyticalLab) -> None:
    scope = scoped(analytical_lab, *SHIPMENT)
    assert [identifier for identifier, _ in await found(scope, "E002")] == ["E002"]


async def test_short_queries_keep_exact_substring_matching(analytical_lab: AnalyticalLab) -> None:
    scope = scoped(analytical_lab, *SHIPMENT)
    assert [identifier for identifier, _ in await found(scope, "HL")] == ["E001", "E002"]
    assert [identifier for identifier, _ in await found(scope, "")] == ["E001", "E002", "E003"]
