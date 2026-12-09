from test_quality_engine import joined, parsed, policy, preview

from harbor.dataset_contracts import MappedRecord, PreviewResult
from harbor.quality_contracts import (
    AllowedValuesCheck,
    JoinMatchCheck,
    NumericRangeCheck,
    RequiredCheck,
)


def test_property_failure_reports_presence_value_and_property_name() -> None:
    from harbor.quality_engine import evaluate_quality

    rule = RequiredCheck(id="r", name="Arbitrary", severity="blocking", property_name="value")
    missing = MappedRecord(source_id="2", name="Two", properties={}, row_number=2, locator="row 2")
    value = PreviewResult(records=[preview([None]).records[0], missing])
    result = evaluate_quality(policy(rule), value, parsed(2)).results[0]
    assert result.expected == {"required": True, "property_name": "value"}
    assert [(r.value, r.present) for r in result.affected_rows] == [(None, True), (None, False)]


def test_allowed_and_numeric_report_property_and_observed_values() -> None:
    from harbor.quality_engine import evaluate_quality

    allowed = AllowedValuesCheck(
        id="a", name="Arbitrary", severity="warning", property_name="value", values=("x",)
    )
    numeric = NumericRangeCheck(
        id="n", name="Arbitrary", severity="blocking", property_name="value", minimum=2
    )
    contract = policy(allowed).model_copy(update={"checks": (allowed, numeric)})
    report = evaluate_quality(contract, preview([1]), parsed(1))
    assert report.results[0].expected == {"values": ["x"], "property_name": "value"}
    assert report.results[1].expected == {"minimum": 2, "maximum": None, "property_name": "value"}
    assert [(r.affected_rows[0].value, r.affected_rows[0].present) for r in report.results] == [
        (1, True),
        (1, True),
    ]


def test_arbitrarily_large_integer_remains_numeric() -> None:
    from harbor.quality_engine import evaluate_quality

    rule = NumericRangeCheck(
        id="n", name="Number", severity="blocking", property_name="value", minimum=0
    )
    result = evaluate_quality(policy(rule), preview([10**400]), parsed(1)).results[0]
    assert result.status == "passed"


def test_join_threshold_compares_exact_counts_not_rounded_observed_percent() -> None:
    from harbor.quality_engine import evaluate_quality

    value = joined("inner")
    assert value.pipeline_run and value.pipeline_run.join
    value = value.model_copy(
        update={
            "pipeline_run": value.pipeline_run.model_copy(
                update={
                    "join": value.pipeline_run.join.model_copy(update={"unmatched_rows": [2, 3]})
                }
            )
        }
    )
    rule = JoinMatchCheck(
        id="j", name="Join", severity="blocking", minimum_percent=33.333333333333336
    )
    result = evaluate_quality(policy(rule), value, parsed(3)).results[0]
    assert result.status == "failed"
    assert result.observed == rule.minimum_percent
