import json
from hashlib import sha256
from typing import Literal
from uuid import uuid4

import pytest

from harbor.dataset_contracts import (
    MappedRecord,
    ParsedUpload,
    PreviewResult,
    SourceRow,
    ValidationIssue,
)
from harbor.join_contracts import JoinRun, ReferenceManifest
from harbor.ontology_contracts import PropertyValue
from harbor.pipeline_contracts import PipelineRun
from harbor.quality_contracts import (
    AllowedValuesCheck,
    JoinMatchCheck,
    NumericRangeCheck,
    QualityCheck,
    QualityPolicyVersion,
    RequiredCheck,
    RowCountCheck,
)


def policy(check: QualityCheck) -> QualityPolicyVersion:
    return QualityPolicyVersion(
        dataset_id="data",
        version=1,
        name="Quality",
        checks=(check,),
        request_id=uuid4(),
        created_by="editor",
        created_at="2026-09-26T00:00:00Z",
    )


def preview(values: list[PropertyValue]) -> PreviewResult:
    return PreviewResult(
        records=[
            MappedRecord(
                source_id=str(i),
                name=str(i),
                properties={"value": value},
                row_number=i,
                locator=f"row {i}",
            )
            for i, value in enumerate(values, 1)
        ]
    )


def parsed(count: int) -> ParsedUpload:
    return ParsedUpload(
        fields=["raw"],
        rows=[
            SourceRow(number=i, locator=f"row {i}", values={"raw": str(i)})
            for i in range(1, count + 1)
        ],
    )


def joined(mode: Literal["left", "inner"], empty: bool = False) -> PreviewResult:
    join = JoinRun(
        reference=ReferenceManifest(
            dataset_id="reference",
            revision_id="r",
            source_sha256="a" * 64,
            mapping_version=1,
            snapshot_sha256="b" * 64,
        ),
        step_index=0,
        field="raw",
        mode=mode,
        matches=[],
        outputs={"name": "joined"},
        matched_rows=[] if empty else [1],
        unmatched_rows=[] if empty else [2],
    )
    return preview([] if empty else ["ok"]).model_copy(
        update={
            "pipeline_run": PipelineRun(
                engine_version="1",
                output_sha256="c" * 64,
                input_rows=0 if empty else 2,
                output_rows=0 if empty else 1,
                fields=[],
                steps=[],
                derivations=[],
                excluded_rows=[2] if mode == "inner" and not empty else [],
                join=join,
            )
        }
    )


def test_required_distinguishes_missing_blank_null_from_false_zero() -> None:
    from harbor.quality_engine import evaluate_quality

    rule = RequiredCheck(id="required", name="Required", severity="blocking", property_name="value")
    result = evaluate_quality(policy(rule), preview([None, "  ", False, 0]), parsed(4)).results[0]
    assert result.status == "failed"
    assert result.severity == "blocking"
    assert [(r.row_number, r.locator, r.source_id) for r in result.affected_rows] == [
        (1, "row 1", "1"),
        (2, "row 2", "2"),
    ]


def test_allowed_values_preserves_scalar_type() -> None:
    from harbor.quality_engine import evaluate_quality

    rule = AllowedValuesCheck(
        id="allowed", name="Allowed", severity="warning", property_name="value", values=(1,)
    )
    result = evaluate_quality(policy(rule), preview([1, True, "1", 1.0, None]), parsed(5)).results[
        0
    ]
    assert result.status == "failed"
    assert result.severity == "warning"
    assert [r.row_number for r in result.affected_rows] == [2, 3, 4, 5]


@pytest.mark.parametrize(
    "values,status,affected",
    [
        ([1, 2], "passed", []),
        ([0, 3], "failed", [1, 2]),
        ([True, "1", None], "not_evaluable", [1, 2, 3]),
    ],
)
def test_numeric_ranges_are_inclusive_and_require_numbers(
    values: list[PropertyValue], status: str, affected: list[int]
) -> None:
    from harbor.quality_engine import evaluate_quality

    rule = NumericRangeCheck(
        id="range", name="Range", severity="blocking", property_name="value", minimum=1, maximum=2
    )
    result = evaluate_quality(policy(rule), preview(values), parsed(len(values))).results[0]
    assert result.status == status
    assert [r.row_number for r in result.affected_rows] == affected


def test_row_count_uses_output_records_and_evaluates_zero() -> None:
    from harbor.quality_engine import evaluate_quality

    rule = RowCountCheck(id="count", name="Count", severity="blocking", minimum=0, maximum=0)
    result = evaluate_quality(policy(rule), preview([]), parsed(4)).results[0]
    assert result.status == "passed"
    assert result.observed == 0


@pytest.mark.parametrize("mode", ["left", "inner"])
def test_join_denominator_includes_unmatched_and_excluded_rows(mode: Literal["left", "inner"]):
    from harbor.quality_engine import evaluate_quality

    rule = JoinMatchCheck(id="join", name="Join", severity="blocking", minimum_percent=75)
    result = evaluate_quality(policy(rule), joined(mode), parsed(2)).results[0]
    assert result.status == "failed"
    assert result.observed == 50
    assert [(r.row_number, r.locator, r.source_id) for r in result.affected_rows] == [
        (2, "row 2", None)
    ]


@pytest.mark.parametrize("value", [PreviewResult(), joined("inner", empty=True)])
def test_absent_join_or_zero_denominator_is_not_evaluable(value: PreviewResult) -> None:
    from harbor.quality_engine import evaluate_quality

    rule = JoinMatchCheck(id="join", name="Join", severity="warning", minimum_percent=0)
    result = evaluate_quality(policy(rule), value, parsed(0)).results[0]
    assert result.status == "not_evaluable"
    assert result.observed is None


def test_invalid_preview_never_passes_a_successfully_mapped_subset() -> None:
    from harbor.quality_engine import evaluate_quality

    rules = (
        RequiredCheck(id="r", name="R", severity="blocking", property_name="value"),
        RowCountCheck(id="c", name="C", severity="warning", minimum=1),
        JoinMatchCheck(id="j", name="J", severity="blocking", minimum_percent=0),
    )
    contract = policy(rules[0]).model_copy(update={"checks": rules})
    value = preview(["valid"]).model_copy(
        update={"errors": [ValidationIssue(row=2, message="bad")]}
    )
    report = evaluate_quality(contract, value, parsed(2))
    assert [r.status for r in report.results] == ["not_evaluable"] * 3


def test_report_digest_is_deterministic_and_does_not_hash_embedded_quality() -> None:
    from harbor.quality_engine import evaluate_quality

    rule = RowCountCheck(id="c", name="Count", severity="warning", minimum=1)
    contract, value = policy(rule), preview([1])
    report = evaluate_quality(contract, value, parsed(1))
    assert report.results[0].expected == {"minimum": 1, "maximum": None}
    value = value.model_copy(update={"quality_report": report})
    assert evaluate_quality(contract, value, parsed(1)) == report
    payload = report.model_dump(mode="json", exclude={"digest"})
    assert (
        report.digest
        == sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()
    )
