import json
from decimal import ROUND_UP, Inexact, localcontext

import pytest
from pydantic import JsonValue
from test_summary_engine import definition, properties, record

from harbor.ontology_contracts import PropertyDefinition, PropertyValue
from harbor.summary_contracts import MAX_SUMMARY_BYTES, SummaryDefinition, SummaryResult
from harbor.summary_engine import SummaryError, calculate_summary


@pytest.mark.parametrize("group_by", [(), ("key",)])
def test_one_thousand_rows_and_groups_are_complete(group_by: tuple[str, ...]) -> None:
    rows = [record(str(i), {"key": str(i), "value": i}) for i in range(1000)]
    result = calculate_summary(definition(group_by), rows, properties())
    assert result.input_rows == 1000
    assert len(result.groups) == (1000 if group_by else 1)
    counts = [group.measures[0].value for group in result.groups]
    assert counts == ([1] * 1000 if group_by else [1000])


@pytest.mark.parametrize("group_by", [(), ("key",)])
def test_one_thousand_and_one_rows_fail_without_truncation(group_by: tuple[str, ...]) -> None:
    rows = [record(str(i), {"key": str(i), "value": i}) for i in range(1001)]
    with pytest.raises(SummaryError, match="1,000"):
        calculate_summary(definition(group_by), rows, properties())


def test_canonical_byte_limit_accepts_exact_boundary_and_rejects_one_more() -> None:
    initial = calculate_summary(definition(("key",)), [record("a", {"key": ""})], properties())
    size = len(
        json.dumps(
            initial.model_dump(mode="json"),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    )
    value = "x" * (MAX_SUMMARY_BYTES - size)
    exact = calculate_summary(definition(("key",)), [record("a", {"key": value})], properties())
    assert exact.groups[0].keys[0].value == value
    with pytest.raises(SummaryError, match="2 MiB"):
        calculate_summary(definition(("key",)), [record("a", {"key": value + "x"})], properties())


def test_byte_limit_counts_utf8_bytes() -> None:
    value = "界" * (MAX_SUMMARY_BYTES // 2)
    with pytest.raises(SummaryError, match="2 MiB"):
        calculate_summary(definition(("key",)), [record("a", {"key": value})], properties())


def test_result_budget_includes_contribution_arrays() -> None:
    rows = [record(str(i) + "x" * 800, {"value": 1}) for i in range(1000)]
    with pytest.raises(SummaryError, match="2 MiB"):
        calculate_summary(definition(), rows, properties())


@pytest.mark.parametrize("name", ["amount", "balance", "fee_minor", "AMOUNT"])
def test_monetary_totals_are_separated_by_currency(name: str) -> None:
    saved = SummaryDefinition.model_validate(
        {
            "dataset_id": "d",
            "group_by": ["currency"],
            "measures": [{"op": "sum", "name": "total", "property": name}],
        }
    )
    declared = [
        PropertyDefinition(name=name, label=name, kind="number"),
        PropertyDefinition(name="currency", label="Currency", kind="text"),
    ]
    rows = [
        record("a", {name: 1.1, "currency": "USD"}),
        record("b", {name: -0.1, "currency": "USD"}),
        record("c", {name: 2, "currency": "TWD"}),
    ]
    result = calculate_summary(saved, rows, declared)
    assert {g.keys[0].value: g.measures[0].value for g in result.groups} == {"USD": "1", "TWD": "2"}


@pytest.mark.parametrize("unit", [None, "", " ", False, 0])
def test_money_requires_valid_currency_for_contributions(unit: PropertyValue) -> None:
    saved = SummaryDefinition.model_validate(
        {
            "dataset_id": "d",
            "group_by": ["unit"],
            "measures": [
                {"op": "sum", "name": "total", "property": "value", "currency_property": "unit"}
            ],
        }
    )
    declared = [*properties(), PropertyDefinition(name="unit", label="Unit", kind="text")]
    with pytest.raises(SummaryError):
        calculate_summary(saved, [record("a", {"value": 1, "unit": unit})], declared)


def test_explicit_currency_property_supports_custom_monetary_field() -> None:
    saved = SummaryDefinition.model_validate(
        {
            "dataset_id": "d",
            "group_by": ["unit"],
            "measures": [
                {"op": "sum", "name": "total", "property": "value", "currency_property": "unit"}
            ],
        }
    )
    declared = [*properties(), PropertyDefinition(name="unit", label="Unit", kind="text")]
    result = calculate_summary(saved, [record("a", {"value": -3, "unit": "EUR"})], declared)
    assert result.groups[0].measures[0].value == "-3"


@pytest.mark.parametrize("value", [[], {}, float("inf"), float("nan")])
def test_group_keys_reject_composites_and_nonfinite_numbers(value: PropertyValue) -> None:
    row = record("a", {})
    row.properties["key"] = value
    with pytest.raises(SummaryError):
        calculate_summary(definition(("key",)), [row], properties())


def test_decimal_exponent_extremes_ignore_ambient_context() -> None:
    rows = [
        record("a", {"value": 1e308}),
        record("b", {"value": 5e-324}),
        record("c", {"value": -1e308}),
    ]
    with localcontext() as context:
        context.prec = 1
        context.Emax = 1
        context.Emin = -1
        context.rounding = ROUND_UP
        context.traps[Inexact] = True
        result = calculate_summary(definition(), rows, properties())
    assert result.groups[0].measures[1].value == "0." + "0" * 323 + "5"


def test_huge_integer_is_not_limited_by_float_precision_or_int_string_conversion() -> None:
    rows = [record("a", {"value": 10**5000}), record("b", {"value": -(10**5000) + 1})]
    result = calculate_summary(definition(), rows, properties())
    assert result.groups[0].measures[1].value == "1"


def test_all_missing_and_null_sum_stays_null() -> None:
    result = calculate_summary(
        definition(), [record("a", {}), record("b", {"value": None})], properties()
    )
    measure = result.groups[0].measures[1]
    assert (measure.value, measure.source_ids, measure.missing_count, measure.null_count) == (
        None,
        (),
        1,
        1,
    )


def test_serialized_result_round_trip_and_hashes_are_reproducible() -> None:
    rows = [record("b", {"key": "b", "value": 1.2}), record("a", {"key": "a", "value": 3})]
    result = calculate_summary(definition(("key",)), rows, properties())
    reversed_result = calculate_summary(definition(("key",)), rows[::-1], properties()[::-1])
    encoded: dict[str, JsonValue] = json.loads(result.model_dump_json())
    assert SummaryResult.model_validate(encoded) == result == reversed_result
    assert len(result.result_sha256) == len(result.lineage_sha256) == 64


def test_duplicate_declared_properties_are_rejected() -> None:
    with pytest.raises(SummaryError):
        calculate_summary(definition(), [], properties() * 2)
