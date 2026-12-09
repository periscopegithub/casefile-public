from typing import TypeAlias, assert_never

from pydantic import JsonValue

from harbor.dataset_contracts import SourceRow
from harbor.dataset_parser import MAX_BYTES, DatasetError
from harbor.pipeline_contracts import (
    ConcatStep,
    FilterStep,
    LookupStep,
    LowercaseStep,
    TrimStep,
    UppercaseStep,
)

DerivationStep: TypeAlias = TrimStep | UppercaseStep | LowercaseStep | LookupStep | ConcatStep


def matches_filter(row: SourceRow, step: FilterStep) -> bool:
    present = step.field in row.values
    value = row.values.get(step.field)
    match step.predicate:
        case "missing":
            return not present
        case "null":
            return present and value is None
        case "equals":
            return present and type(value) is type(step.value) and value == step.value
        case "in":
            return present and any(
                type(value) is type(item) and value == item for item in step.values
            )
        case _:
            assert_never(step.predicate)


def keep_row(row: SourceRow, step: FilterStep) -> bool:
    matched = matches_filter(row, step)
    match step.mode:
        case "keep":
            return matched
        case "exclude":
            return not matched
        case _:
            assert_never(step.mode)


def derive_row(row: SourceRow, step: DerivationStep) -> SourceRow:
    value: JsonValue
    match step:
        case ConcatStep():
            parts: list[str] = []
            for field in step.fields:
                part = row.values.get(field)
                if not isinstance(part, str):
                    raise DatasetError(
                        f"Row {row.number}: concat requires present strings: {field}"
                    )
                parts.append(part)
            if sum(map(len, parts)) + len(step.separator) * (len(parts) - 1) > MAX_BYTES:
                raise DatasetError("Pipeline concat exceeds 2 MiB")
            value = step.separator.join(parts)
        case TrimStep() | UppercaseStep() | LowercaseStep() | LookupStep():
            if step.field not in row.values:
                return row
            source = row.values[step.field]
            if source is None:
                value = None
            else:
                if not isinstance(source, str):
                    raise DatasetError(f"Row {row.number}: {step.op} requires text: {step.field}")
                match step:
                    case TrimStep():
                        value = source.strip()
                    case UppercaseStep():
                        value = source.upper()
                    case LowercaseStep():
                        value = source.lower()
                    case LookupStep():
                        if source not in step.values:
                            raise DatasetError(
                                f"Row {row.number}: lookup has no match: {step.field}"
                            )
                        value = step.values[source]
                    case _:
                        assert_never(step)
        case _:
            assert_never(step)
    return SourceRow(
        number=row.number, locator=row.locator, values={**row.values, step.output: value}
    )
