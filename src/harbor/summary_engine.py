from decimal import Decimal
from hashlib import sha256
from typing import assert_never

from pydantic import JsonValue

from harbor.dataset_contracts import MappedRecord
from harbor.ontology_contracts import PropertyDefinition
from harbor.summary_contracts import (
    MAX_SUMMARY_BYTES,
    MAX_SUMMARY_GROUPS,
    MAX_SUMMARY_ROWS,
    SUMMARY_ENGINE_VERSION,
    CountMeasure,
    SummaryDefinition,
    SummaryGroup,
    SummaryGroupKey,
    SummaryMeasure,
    SummaryMeasureResult,
    SummaryResult,
    SumMeasure,
    currency_property,
)
from harbor.summary_values import (
    SummaryError as SummaryError,
)
from harbor.summary_values import canonical_bytes, exact_sum, group_key, numeric_value


def required_currencies(measure: SumMeasure, has_source_currency: bool) -> tuple[str, ...]:
    explicit = currency_property(measure)
    fields = ["currency"] if has_source_currency else []
    if explicit is not None and explicit not in fields:
        fields.append(explicit)
    return tuple(fields)


def validate_definition(
    definition: SummaryDefinition,
    properties: list[PropertyDefinition],
) -> None:
    declared = {prop.name: prop for prop in properties}
    if len(declared) != len(properties):
        raise SummaryError("Declared property names must be unique")
    for name in definition.group_by:
        if name not in declared:
            raise SummaryError(f"Unknown grouping property: {name}")
    for measure in definition.measures:
        match measure:
            case CountMeasure():
                pass
            case SumMeasure():
                prop = declared.get(measure.property)
                if prop is None or prop.kind not in {"integer", "number"}:
                    raise SummaryError(
                        f"Sum requires a declared numeric property: {measure.property}"
                    )
                for currency in required_currencies(measure, "currency" in declared):
                    if currency not in definition.group_by:
                        raise SummaryError(f"Sum requires grouping by {currency}")
                    if declared[currency].kind != "text":
                        raise SummaryError(f"Currency property must be declared text: {currency}")
            case unreachable:
                assert_never(unreachable)


def measure_result(
    measure: SummaryMeasure,
    rows: list[MappedRecord],
    has_source_currency: bool,
) -> SummaryMeasureResult:
    match measure:
        case CountMeasure():
            return SummaryMeasureResult(
                name=measure.name,
                op="count",
                value=len(rows),
                source_ids=tuple(sorted(row.source_id for row in rows)),
            )
        case SumMeasure():
            values: list[Decimal] = []
            contributors: list[str] = []
            missing_count = null_count = 0
            currencies = required_currencies(measure, has_source_currency)
            for row in rows:
                if measure.property not in row.properties:
                    missing_count += 1
                    continue
                value = row.properties[measure.property]
                if value is None:
                    null_count += 1
                    continue
                number = numeric_value(value)
                for currency in currencies:
                    match row.properties.get(currency):
                        case str() as unit:
                            if not unit.strip():
                                raise SummaryError(f"Monetary contribution requires {currency}")
                        case bool() | int() | float() | list() | dict() | None:
                            raise SummaryError(f"Numeric monetary contribution requires {currency}")
                        case unreachable:
                            assert_never(unreachable)
                values.append(number)
                contributors.append(row.source_id)
            return SummaryMeasureResult(
                name=measure.name,
                op="sum",
                value=exact_sum(values),
                source_ids=tuple(sorted(contributors)),
                missing_count=missing_count,
                null_count=null_count,
            )
        case unreachable:
            assert_never(unreachable)


def calculate_summary(
    definition: SummaryDefinition,
    records: list[MappedRecord],
    properties: list[PropertyDefinition],
) -> SummaryResult:
    """Bound complete results; hash aggregate values separately from source membership."""
    if len(records) > MAX_SUMMARY_ROWS:
        raise SummaryError("Summary input exceeds 1,000 rows")
    validate_definition(definition, properties)
    has_source_currency = any(prop.name == "currency" for prop in properties)
    grouped: dict[tuple[SummaryGroupKey, ...], list[MappedRecord]] = {}
    if not definition.group_by:
        grouped[()] = []
    for row in records:
        keys = tuple(group_key(name, row) for name in definition.group_by)
        grouped.setdefault(keys, []).append(row)
        if len(grouped) > MAX_SUMMARY_GROUPS:
            raise SummaryError("Summary exceeds 1,000 groups")
    groups = tuple(
        SummaryGroup(
            keys=keys,
            input_rows=len(rows),
            source_ids=tuple(sorted(row.source_id for row in rows)),
            measures=tuple(
                measure_result(measure, rows, has_source_currency)
                for measure in definition.measures
            ),
        )
        for keys, rows in sorted(
            grouped.items(),
            key=lambda item: canonical_bytes([key.model_dump() for key in item[0]]),
        )
    )
    value_groups: list[JsonValue] = [
        group.model_dump(
            mode="json",
            exclude={
                "source_ids": True,
                "measures": {"__all__": {"source_ids"}},
            },
        )
        for group in groups
    ]
    result_hash = sha256(
        canonical_bytes(
            {
                "engine_version": SUMMARY_ENGINE_VERSION,
                "definition": definition.model_dump(
                    mode="json", include={"dataset_id", "group_by", "measures"}
                ),
                "input_rows": len(records),
                "groups": value_groups,
            }
        )
    ).hexdigest()
    lineage_hash = sha256(
        canonical_bytes(
            [
                {
                    "keys": [key.model_dump(mode="json") for key in group.keys],
                    "source_ids": list(group.source_ids),
                    "measures": [
                        {
                            "name": measure.name,
                            "source_ids": list(measure.source_ids),
                            "missing_count": measure.missing_count,
                            "null_count": measure.null_count,
                        }
                        for measure in group.measures
                    ],
                }
                for group in groups
            ]
        )
    ).hexdigest()
    result = SummaryResult(
        input_rows=len(records),
        groups=groups,
        result_sha256=result_hash,
        lineage_sha256=lineage_hash,
    )
    if len(canonical_bytes(result.model_dump(mode="json"))) > MAX_SUMMARY_BYTES:
        raise SummaryError("Summary exceeds the 2 MiB canonical result bound")
    return result
