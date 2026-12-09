from decimal import localcontext
from importlib.util import find_spec

import pytest

from harbor.dataset_contracts import MappedRecord
from harbor.ontology_contracts import PropertyDefinition, PropertyValue
from harbor.summary_contracts import SummaryDefinition


def record(source_id: str, values: dict[str, PropertyValue]) -> MappedRecord:
    return MappedRecord(
        source_id=source_id,
        name=source_id,
        properties=values,
        locator="row",
        row_number=1,
    )


def definition(group_by: tuple[str, ...] = ()) -> SummaryDefinition:
    return SummaryDefinition.model_validate(
        {
            "dataset_id": "d",
            "group_by": group_by,
            "measures": [
                {"op": "count", "name": "rows"},
                {"op": "sum", "name": "total", "property": "value"},
            ],
        }
    )


def properties() -> list[PropertyDefinition]:
    return [
        PropertyDefinition(name="key", label="Key", kind="json"),
        PropertyDefinition(name="value", label="Value", kind="number"),
    ]


def test_exact_sum_counts_and_contribution_lineage() -> None:
    assert find_spec("harbor.summary_engine") is not None
    from harbor.summary_engine import calculate_summary

    rows = [
        record("a", {"value": 0.1}),
        record("b", {"value": 0.2}),
        record("c", {"value": -0.1}),
        record("missing", {}),
        record("null", {"value": None}),
    ]
    result = calculate_summary(definition(), rows, properties())
    count, total = result.groups[0].measures
    assert (result.input_rows, count.value, total.value) == (5, 5, "0.2")
    assert total.source_ids == ("a", "b", "c")
    assert (total.missing_count, total.null_count) == (1, 1)
    assert count.source_ids == ("a", "b", "c", "missing", "null")


def test_group_keys_distinguish_missing_null_empty_false_and_zero() -> None:
    from harbor.summary_engine import calculate_summary

    rows = [
        record("missing", {}),
        record("null", {"key": None}),
        record("empty", {"key": ""}),
        record("false", {"key": False}),
        record("zero", {"key": 0}),
        record("float_zero", {"key": 0.0}),
        record("text_zero", {"key": "0"}),
    ]
    result = calculate_summary(definition(("key",)), rows, properties())
    groups = {(group.keys[0].kind, group.keys[0].value): group for group in result.groups}
    assert set(groups) == {
        ("missing", None),
        ("null", None),
        ("string", ""),
        ("boolean", False),
        ("number", "0"),
        ("string", "0"),
    }
    assert groups[("number", "0")].input_rows == 2


@pytest.mark.parametrize("group_by, expected", [((), [(0, None)]), (("key",), [])])
def test_empty_input(group_by: tuple[str, ...], expected: list[tuple[int, None]]) -> None:
    from harbor.summary_engine import calculate_summary

    result = calculate_summary(definition(group_by), [], properties())
    assert [(g.measures[0].value, g.measures[1].value) for g in result.groups] == expected
    assert result.input_rows == 0


def test_order_and_decimal_context_do_not_change_result() -> None:
    from harbor.summary_engine import calculate_summary

    rows = [
        record("a", {"value": 10**60}),
        record("b", {"value": 0.001}),
        record("c", {"value": -(10**60)}),
        record("d", {"value": -0.002}),
    ]
    with localcontext() as context:
        context.prec = 2
        forward = calculate_summary(definition(), rows, properties())
        reverse = calculate_summary(definition(), rows[::-1], properties())
    assert forward == reverse
    assert forward.groups[0].measures[1].value == "-0.001"


def test_source_identity_changes_only_lineage_hash() -> None:
    from harbor.summary_engine import calculate_summary

    first = calculate_summary(definition(), [record("a", {"value": 1})], properties())
    second = calculate_summary(definition(), [record("b", {"value": 1})], properties())
    assert first.result_sha256 == second.result_sha256
    assert first.lineage_sha256 != second.lineage_sha256


@pytest.mark.parametrize("value", [True, "2", "", [], {}, float("nan"), float("inf")])
def test_sum_rejects_non_numeric_and_non_finite(value: PropertyValue) -> None:
    from harbor.summary_engine import SummaryError, calculate_summary

    row = record("bad", {})
    row.properties["value"] = value
    with pytest.raises(SummaryError):
        calculate_summary(definition(), [row], properties())


@pytest.mark.parametrize("kind", ["text", "boolean", "json", "date", "timestamp"])
def test_sum_requires_declared_numeric_property(kind: str) -> None:
    from harbor.summary_engine import SummaryError, calculate_summary

    declared = PropertyDefinition.model_validate({"name": "value", "label": "V", "kind": kind})
    with pytest.raises(SummaryError):
        calculate_summary(definition(), [], [declared])


def test_unknown_grouping_property_rejected_even_without_rows() -> None:
    from harbor.summary_engine import SummaryError, calculate_summary

    with pytest.raises(SummaryError):
        calculate_summary(definition(("unknown",)), [], properties())
