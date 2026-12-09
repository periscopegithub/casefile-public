from decimal import Decimal
from typing import Final, Literal, TypedDict, assert_never
from urllib.parse import quote

from pydantic import JsonValue

from harbor.analytical_contracts import (
    AnalyticalReference,
    AnalyticalToolResult,
    ComparisonReference,
    SummaryReference,
)
from harbor.analytical_references import identify, unavailable
from harbor.quality_contracts import QualityReport
from harbor.summary_contracts import (
    CountMeasure,
    SummaryGroup,
    SummaryMeasure,
    SummaryVersion,
    SumMeasure,
    currency_property,
)
from harbor.summary_run_contracts import SummaryRun, canonical_sha256
from harbor.summary_values import canonical_bytes, exact_sum

CALCULATION_BASIS: Final = (
    "Computed from the published mapped rows of the pinned input revision. Current displayed "
    "object values, later object edits and newer revisions do not change this published result."
)


def quality_value(value: JsonValue) -> JsonValue:
    size = len(canonical_bytes(value))
    return (
        value
        if size <= 512
        else {
            "omitted": True,
            "utf8_bytes": size,
            "sha256": canonical_sha256(value),
        }
    )


def quality_summary(report: QualityReport | None) -> JsonValue:
    if report is None:
        return None
    return {
        "policy_version": report.policy_version,
        "evaluator_version": report.evaluator_version,
        "digest": report.digest,
        "check_count": len(report.results),
        "results": [
            {
                "check_id": check.check_id,
                "name": check.name,
                "severity": check.severity,
                "status": check.status,
                "message": quality_value(check.message),
                "expected": quality_value(check.expected),
                "observed": quality_value(check.observed),
                "affected_row_count": len(check.affected_rows),
                "affected_rows_omitted": bool(check.affected_rows),
            }
            for check in report.results
        ],
    }


def summary_context(run: SummaryRun, definition: SummaryVersion) -> JsonValue:
    if run.result is None:
        raise unavailable()
    dataset_id, revision_id = (
        quote(value, safe="") for value in (run.dataset_id, run.input_revision_id)
    )
    return {
        "summary_id": run.summary_id,
        "run_id": run.id,
        "dataset_id": run.dataset_id,
        "input_revision_id": run.input_revision_id,
        "published_at": run.reviewed_at,
        "input_revision_url": f"/api/datasets/{dataset_id}/revisions/{revision_id}",
        "definition": definition.model_dump(mode="json"),
        "input_rows": run.result.input_rows,
        "input_quality_report": quality_summary(run.input_quality_report),
        "input_acknowledged_warning_ids": list(run.input_acknowledged_warning_ids),
        "calculation_basis": CALCULATION_BASIS,
    }


def group_key(group: SummaryGroup) -> str:
    return canonical_bytes([key.model_dump(mode="json") for key in group.keys]).decode("utf-8")


class MeasureUnits(TypedDict):
    unit: Literal["count", "minor_units", "numeric"]
    currency: str | None


def measure_units(measure: SummaryMeasure, group: SummaryGroup) -> MeasureUnits:
    match measure:
        case CountMeasure():
            return {"unit": "count", "currency": None}
        case SumMeasure():
            currency = next(
                (
                    key.value
                    for key in group.keys
                    if key.property == currency_property(measure)
                    and key.kind == "string"
                    and isinstance(key.value, str)
                ),
                None,
            )
            return {
                "unit": "minor_units" if measure.property.endswith("_minor") else "numeric",
                "currency": currency,
            }
        case unreachable:
            assert_never(unreachable)


def summary_references(
    run: SummaryRun,
    definition: SummaryVersion,
    index: int,
) -> tuple[AnalyticalReference, ...]:
    if run.result is None:
        raise unavailable()
    group = run.result.groups[index]
    measures = {measure.name: measure for measure in definition.measures}
    return tuple(
        identify(
            SummaryReference(
                id="",
                summary_id=run.summary_id,
                run_id=run.id,
                input_revision_id=run.input_revision_id,
                result_sha256=run.result.result_sha256,
                group_index=index,
                group_key=group_key(group),
                measure=measure.name,
                value=measure.value,
                contributing_count=len(measure.source_ids),
                missing_count=measure.missing_count,
                null_count=measure.null_count,
                **measure_units(measures[measure.name], group),
            )
        )
        for measure in group.measures
    )


def comparison_groups(
    earlier: tuple[SummaryRun, SummaryVersion],
    later: tuple[SummaryRun, SummaryVersion],
    measure_name: str = "",
) -> list[AnalyticalToolResult]:
    first, first_definition = earlier
    second, second_definition = later
    if (
        first.summary_id != second.summary_id
        or first.id == second.id
        or first.result is None
        or second.result is None
        or first_definition.dataset_id != second_definition.dataset_id
        or first_definition.group_by != second_definition.group_by
        or first_definition.measures != second_definition.measures
        or first.engine_version != second.engine_version
        or (measure_name and measure_name not in {m.name for m in first_definition.measures})
    ):
        raise unavailable()
    before = {group_key(g): (i, g) for i, g in enumerate(first.result.groups)}
    after = {group_key(g): (i, g) for i, g in enumerate(second.result.groups)}
    if len(before) != len(first.result.groups) or len(after) != len(second.result.groups):
        raise unavailable()
    results: list[AnalyticalToolResult] = []
    for key in sorted(before.keys() | after.keys()):
        old, new = before.get(key), after.get(key)
        group = (new or before[key])[1]
        references: list[AnalyticalReference] = []
        if old is not None:
            references.extend(summary_references(first, first_definition, old[0]))
        if new is not None:
            references.extend(summary_references(second, second_definition, new[0]))
        if measure_name:
            references = [r for r in references if getattr(r, "measure", None) == measure_name]
        comparisons: list[AnalyticalReference] = []
        for index, measure in enumerate(first_definition.measures):
            if measure_name and measure.name != measure_name:
                continue
            a = old[1].measures[index].value if old is not None else None
            b = new[1].measures[index].value if new is not None else None
            difference = None
            if a is not None and b is not None:
                difference = exact_sum([Decimal(b), Decimal(a).copy_negate()])
            change = "changed"
            if old is None:
                change = "added"
            elif new is None:
                change = "absent"
            elif old[1].measures[index].model_dump(exclude={"source_ids"}) == (
                new[1].measures[index].model_dump(exclude={"source_ids"})
            ):
                change = "unchanged"
            comparison = ComparisonReference.model_validate(
                {
                    "id": "",
                    "summary_id": first.summary_id,
                    "earlier_run_id": first.id,
                    "later_run_id": second.id,
                    "group_key": key,
                    "measure": measure.name,
                    "earlier": a,
                    "later": b,
                    "difference": difference,
                    "change": change,
                    **measure_units(measure, group),
                }
            )
            comparisons.append(identify(comparison))
        results.append(
            AnalyticalToolResult(
                data={
                    "group_key": key,
                    "comparisons": [r.model_dump(mode="json") for r in comparisons],
                },
                references=tuple([*references, *comparisons]),
            )
        )
    return results
