from __future__ import annotations

import json
from fractions import Fraction
from hashlib import sha256
from math import isfinite
from typing import TYPE_CHECKING, Final, TypeGuard, assert_never

from pydantic import JsonValue

from harbor.ontology_contracts import PropertyValue
from harbor.quality_contracts import (
    AllowedValuesCheck,
    JoinMatchCheck,
    NumericRangeCheck,
    QualityAffectedRow,
    QualityCheck,
    QualityCheckResult,
    QualityPolicyVersion,
    QualityReport,
    QualityStatus,
    RequiredCheck,
    RowCountCheck,
)

if TYPE_CHECKING:
    from harbor.dataset_contracts import ParsedUpload, PreviewResult

EVALUATOR_VERSION: Final = "1"


def _present(value: PropertyValue) -> bool:
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def _number(value: PropertyValue) -> TypeGuard[int | float]:
    return (isinstance(value, int) and not isinstance(value, bool)) or (
        isinstance(value, float) and isfinite(value)
    )


def _within(value: int | float, check: NumericRangeCheck | RowCountCheck) -> bool:
    return (check.minimum is None or value >= check.minimum) and (
        check.maximum is None or value <= check.maximum
    )


def _evaluate(
    check: QualityCheck, preview: PreviewResult, parsed: ParsedUpload
) -> QualityCheckResult:
    match check:
        case RequiredCheck():
            expected: JsonValue = {"required": True, "property_name": check.property_name}
        case AllowedValuesCheck():
            expected = {"values": list(check.values), "property_name": check.property_name}
        case NumericRangeCheck():
            expected = {
                "minimum": check.minimum,
                "maximum": check.maximum,
                "property_name": check.property_name,
            }
        case RowCountCheck():
            expected = {"minimum": check.minimum, "maximum": check.maximum}
        case JoinMatchCheck():
            expected = {"minimum_percent": check.minimum_percent}
        case unreachable:
            assert_never(unreachable)
    observed: JsonValue = None
    affected: list[QualityAffectedRow] = []
    status: QualityStatus = "not_evaluable"
    message = "Preview contains validation errors; complete valid input is required"
    if not preview.errors:
        match check:
            case RequiredCheck() | AllowedValuesCheck() | NumericRangeCheck():
                affected, status = _properties(check, preview)
                observed = {"evaluated_rows": len(preview.records), "affected_rows": len(affected)}
                message = "Mapped property check evaluated" if preview.records else "No mapped rows"
            case RowCountCheck():
                observed = len(preview.records)
                status = "passed" if _within(observed, check) else "failed"
                message = "Mapped row count compared with inclusive bounds"
            case JoinMatchCheck():
                join = preview.pipeline_run.join if preview.pipeline_run else None
                message = "No join run is available"
                if join is not None:
                    denominator = len(join.matched_rows) + len(join.unmatched_rows)
                    message = "Join has no input rows"
                    if denominator:
                        observed = 100 * len(join.matched_rows) / denominator
                        passed = 100 * len(join.matched_rows) >= (
                            Fraction(str(check.minimum_percent)) * denominator
                        )
                        status = "passed" if passed else "failed"
                        message = "Matched percentage includes unmatched inner-join exclusions"
                        records = {r.row_number: r for r in preview.records}
                        source_rows = {r.number: r for r in parsed.rows}
                        for number in sorted(join.unmatched_rows):
                            record, source = records.get(number), source_rows.get(number)
                            affected.append(
                                QualityAffectedRow(
                                    row_number=number,
                                    locator=record.locator
                                    if record
                                    else source.locator
                                    if source
                                    else "",
                                    source_id=record.source_id if record else None,
                                )
                            )
            case unreachable:
                assert_never(unreachable)
    return QualityCheckResult(
        check_id=check.id,
        name=check.name,
        severity=check.severity,
        status=status,
        message=message,
        expected=expected,
        observed=observed,
        affected_rows=tuple(affected),
    )


def _properties(
    check: RequiredCheck | AllowedValuesCheck | NumericRangeCheck,
    preview: PreviewResult,
) -> tuple[list[QualityAffectedRow], QualityStatus]:
    affected: list[QualityAffectedRow] = []
    evaluable = bool(preview.records)
    for record in sorted(preview.records, key=lambda r: (r.row_number, r.locator, r.source_id)):
        value = record.properties.get(check.property_name)
        match check:
            case RequiredCheck():
                passed = _present(value)
            case AllowedValuesCheck():
                passed = check.property_name in record.properties and any(
                    type(value) is type(allowed) and value == allowed for allowed in check.values
                )
            case NumericRangeCheck():
                numeric = _number(value)
                evaluable = evaluable and numeric
                passed = numeric and isinstance(value, (int, float)) and _within(value, check)
            case unreachable:
                assert_never(unreachable)
        if not passed:
            affected.append(
                QualityAffectedRow(
                    row_number=record.row_number,
                    locator=record.locator,
                    source_id=record.source_id,
                    value=value,
                    present=check.property_name in record.properties,
                )
            )
    return affected, ("passed" if not affected else "failed") if evaluable else "not_evaluable"


def evaluate_quality(
    policy: QualityPolicyVersion,
    preview: PreviewResult,
    parsed: ParsedUpload,
) -> QualityReport:
    results = tuple(_evaluate(check, preview, parsed) for check in policy.checks)
    report = QualityReport(
        policy_version=policy.version,
        evaluator_version=EVALUATOR_VERSION,
        results=results,
        digest="0" * 64,
    )
    canonical = json.dumps(
        report.model_dump(mode="json", exclude={"digest"}),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return report.model_copy(update={"digest": sha256(canonical.encode()).hexdigest()})
