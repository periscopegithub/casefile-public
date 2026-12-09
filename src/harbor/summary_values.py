import json
from decimal import MAX_EMAX, MIN_EMIN, Context, Decimal, localcontext
from math import isfinite
from typing import assert_never

from pydantic import JsonValue

from harbor.dataset_contracts import MappedRecord
from harbor.ontology_contracts import PropertyValue
from harbor.summary_contracts import MAX_SUMMARY_BYTES, SummaryGroupKey


class SummaryError(ValueError):
    message: str

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def __str__(self) -> str:
        return self.message


def canonical_bytes(value: JsonValue) -> bytes:
    try:
        return json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise SummaryError("Summary values must have a finite, UTF-8 JSON representation") from exc


def numeric_value(value: PropertyValue) -> Decimal:
    match value:
        case bool() | str() | list() | dict() | None:
            raise SummaryError("Sum requires finite numeric values, never booleans or strings")
        case int():
            return Decimal(value)
        case float():
            if not isfinite(value):
                raise SummaryError("Summary numbers must be finite")
            return Decimal(str(value))
        case unreachable:
            assert_never(unreachable)


def decimal_text(value: Decimal) -> str:
    if value.is_zero():
        return "0"
    exponent = int(value.as_tuple().exponent)
    length_bound = len(value.as_tuple().digits) + abs(exponent) + 3
    if length_bound > MAX_SUMMARY_BYTES:
        raise SummaryError("Summary exceeds the 2 MiB canonical result bound")
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def exact_sum(values: list[Decimal]) -> str | None:
    """Size precision from the full exponent span; ambient Decimal context must not round sums."""
    if not values:
        return None
    minimum_exponent = min(int(value.as_tuple().exponent) for value in values)
    maximum_adjusted = max(value.adjusted() for value in values)
    precision = max(1, maximum_adjusted - minimum_exponent + len(str(len(values))) + 2)
    with localcontext(Context(prec=precision, Emax=MAX_EMAX, Emin=MIN_EMIN)):
        return decimal_text(sum(values, Decimal(0)))


def group_key(name: str, record: MappedRecord) -> SummaryGroupKey:
    if name not in record.properties:
        return SummaryGroupKey(property=name, kind="missing")
    value = record.properties[name]
    match value:
        case None:
            return SummaryGroupKey(property=name, kind="null")
        case bool():
            return SummaryGroupKey(property=name, kind="boolean", value=value)
        case str():
            return SummaryGroupKey(property=name, kind="string", value=value)
        case int() | float():
            return SummaryGroupKey(
                property=name, kind="number", value=decimal_text(numeric_value(value))
            )
        case list() | dict():
            raise SummaryError(f"Grouping property {name} must contain scalar values")
        case unreachable:
            assert_never(unreachable)
