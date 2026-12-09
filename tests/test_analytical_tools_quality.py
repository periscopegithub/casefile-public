from base64 import b64decode
from dataclasses import replace
from typing import Final
from uuid import uuid4

import pytest
from test_analytical_tools_support import AnalyticalLab

from harbor.analytical_contracts import AnalyticalToolCall
from harbor.analytical_tools import MAX_OUTPUT_BYTES, execute_tool
from harbor.dataset_parser import parse_upload
from harbor.quality_contracts import QualityAffectedRow, QualityPolicyVersion, QualityReport
from harbor.quality_engine import evaluate_quality
from harbor.summary_review import publication_sha256
from harbor.summary_rows import SummaryRunRow
from harbor.summary_run_contracts import SummaryRun, canonical_sha256

pytest_plugins: Final = ["test_analytical_tools_support"]
pytestmark: Final = pytest.mark.anyio


def historical_quality(lab: AnalyticalLab) -> QualityReport:
    policy = QualityPolicyVersion.model_validate(
        {
            "dataset_id": "people",
            "version": 7,
            "name": "Historical policy",
            "request_id": uuid4(),
            "created_by": "reviewer",
            "created_at": "2026-09-22T00:00:00+00:00",
            "checks": [
                {
                    "id": "age",
                    "name": "Age range",
                    "kind": "numeric_range",
                    "severity": "warning",
                    "property_name": "age",
                    "maximum": 35,
                },
                {
                    "id": "join",
                    "name": "Join coverage",
                    "kind": "join_match",
                    "severity": "warning",
                    "minimum_percent": 95,
                },
                {
                    "id": "rows",
                    "name": "Row count",
                    "kind": "row_count",
                    "severity": "blocking",
                    "minimum": 1,
                },
            ],
        }
    )
    upload = lab.archive.dataset_uploads[0]
    return evaluate_quality(
        policy,
        lab.archive.dataset_revisions[0].preview,
        parse_upload(b64decode(lab.archive.files[upload.source_sha256]), upload.format),
    )


def pin_report(lab: AnalyticalLab, report: QualityReport) -> None:
    run = lab.archive.summary_runs[0].run
    assert run.input_manifest is not None
    report = report.model_copy(
        update={
            "digest": canonical_sha256(
                report.model_dump(mode="json", exclude={"digest"}),
            )
        }
    )
    acknowledged = tuple(
        r.check_id for r in report.results if r.severity == "warning" and r.status != "passed"
    )
    manifest = run.input_manifest.model_copy(
        update={
            "quality_report_digest": report.digest,
            "acknowledged_warning_ids": acknowledged,
        }
    )
    run = run.model_copy(
        update={
            "input_quality_report": report,
            "input_acknowledged_warning_ids": acknowledged,
            "input_manifest": manifest,
            "manifest_sha256": canonical_sha256(manifest.model_dump(mode="json")),
        }
    )
    stored = lab.database.get(SummaryRunRow, run.id)
    assert stored is not None
    stored.payload_json, stored.publication_sha256 = run.model_dump_json(), publication_sha256(run)


async def test_summary_context_exposes_pinned_quality_and_warning_acknowledgements(
    analytical_lab: AnalyticalLab,
) -> None:
    pin_report(analytical_lab, historical_quality(analytical_lab))
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="inspect_summary",
            summary_id="headcount",
            run_id="count-run",
        ),
    )
    assert isinstance(result.data, dict) and isinstance(result.data["context"], dict)
    context = result.data["context"]
    assert context["input_revision_id"] == "revision-1"
    assert context["input_revision_url"] == "/api/datasets/people/revisions/revision-1"
    assert context["input_acknowledged_warning_ids"] == ["age", "join"]
    report = context["input_quality_report"]
    assert isinstance(report, dict) and report["policy_version"] == 7
    checks = report["results"]
    assert isinstance(checks, list)
    assert [
        (r["check_id"], r["status"], r["affected_row_count"]) for r in checks if isinstance(r, dict)
    ] == [
        ("age", "failed", 1),
        ("join", "not_evaluable", 0),
        ("rows", "passed", 0),
    ]
    assert isinstance(checks[0], dict)
    assert checks[0]["expected"] == {"minimum": None, "maximum": 35, "property_name": "age"}
    assert checks[0]["observed"] == {"evaluated_rows": 2, "affected_rows": 1}


async def test_summary_context_states_its_pinned_calculation_basis(
    analytical_lab: AnalyticalLab,
) -> None:
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(tool="inspect_summary", summary_id="headcount", run_id="count-run"),
    )
    assert isinstance(result.data, dict) and isinstance(result.data["context"], dict)
    assert result.data["context"]["calculation_basis"] == (
        "Computed from the published mapped rows of the pinned input revision. Current "
        "displayed object values, later object edits and newer revisions do not change this "
        "published result."
    )


async def test_absent_quality_report_is_not_a_pass(analytical_lab: AnalyticalLab) -> None:
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="inspect_summary",
            summary_id="headcount",
            run_id="count-run",
        ),
    )
    assert isinstance(result.data, dict) and isinstance(result.data["context"], dict)
    assert result.data["context"]["input_quality_report"] is None
    assert result.data["context"]["input_acknowledged_warning_ids"] == []


async def test_large_report_preserves_checks_but_omits_affected_row_details(
    analytical_lab: AnalyticalLab,
) -> None:
    report = historical_quality(analytical_lab)
    rows = tuple(
        QualityAffectedRow(
            row_number=i, locator=f"CSV row {i + 1}", source_id=str(i), value="private detail" * 100
        )
        for i in range(1, 1001)
    )
    checks = tuple(
        report.results[0].model_copy(
            update={
                "check_id": f"check-{i}",
                "affected_rows": rows,
                "observed": {"evaluated_rows": 1000, "affected_rows": 1000},
            }
        )
        for i in range(20)
    )
    pin_report(analytical_lab, report.model_copy(update={"results": checks}))
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="inspect_summary",
            summary_id="headcount",
            run_id="count-run",
        ),
    )
    assert len(result.model_dump_json().encode("utf-8")) <= MAX_OUTPUT_BYTES
    assert isinstance(result.data, dict) and isinstance(result.data["context"], dict)
    quality = result.data["context"]["input_quality_report"]
    assert isinstance(quality, dict) and isinstance(quality["results"], list)
    assert quality["check_count"] == len(quality["results"]) == 20
    assert all(
        isinstance(r, dict)
        and r["affected_row_count"] == 1000
        and r["affected_rows_omitted"] is True
        for r in quality["results"]
    )
    assert "private detail" not in result.model_dump_json()


async def test_object_without_provenance_has_no_claim_references(
    analytical_lab: AnalyticalLab,
) -> None:
    ontology = analytical_lab.scope.workspace.ontology
    assert ontology is not None
    record = ontology.objects[0].model_copy(update={"source": None})
    scope = replace(
        analytical_lab.scope,
        workspace=analytical_lab.scope.workspace.model_copy(
            update={
                "ontology": ontology.model_copy(update={"objects": [record], "assertions": []})
            },
        ),
    )
    result = await execute_tool(
        scope, AnalyticalToolCall(tool="inspect_object", object_id=record.id)
    )
    assert isinstance(result.data, dict) and result.data["total"] == 1
    assert result.references == ()


async def test_oversized_threshold_is_marked_omitted_with_report_link(
    analytical_lab: AnalyticalLab,
) -> None:
    report = historical_quality(analytical_lab)
    check = report.results[0].model_copy(update={"expected": {"values": ["large" * 10000]}})
    pin_report(analytical_lab, report.model_copy(update={"results": (check,)}))
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="inspect_summary",
            summary_id="headcount",
            run_id="count-run",
        ),
    )
    assert isinstance(result.data, dict) and isinstance(result.data["context"], dict)
    quality = result.data["context"]["input_quality_report"]
    assert isinstance(quality, dict) and isinstance(quality["results"], list)
    result_check = quality["results"][0]
    assert isinstance(result_check, dict) and isinstance(result_check["expected"], dict)
    assert result_check["expected"]["omitted"] is True
    assert result_check["status"] == "failed"
    assert len(result.model_dump_json().encode()) <= MAX_OUTPUT_BYTES


@pytest.mark.parametrize("fault", ["digest", "acknowledgements"])
async def test_historical_quality_binding_cannot_be_substituted(
    analytical_lab: AnalyticalLab,
    fault: str,
) -> None:
    pin_report(analytical_lab, historical_quality(analytical_lab))
    stored = analytical_lab.database.get(SummaryRunRow, "count-run")
    assert stored is not None
    run = SummaryRun.model_validate_json(stored.payload_json)
    assert run.input_quality_report is not None
    change = (
        {"input_quality_report": run.input_quality_report.model_copy(update={"digest": "0" * 64})}
        if fault == "digest"
        else {"input_acknowledged_warning_ids": ()}
    )
    run = run.model_copy(update=change)
    stored.payload_json, stored.publication_sha256 = run.model_dump_json(), publication_sha256(run)
    result = await execute_tool(
        analytical_lab.scope,
        AnalyticalToolCall(
            tool="inspect_summary",
            summary_id="headcount",
            run_id="count-run",
        ),
    )
    assert isinstance(result.data, dict) and result.data["error"] == "unavailable"
    assert not result.references
