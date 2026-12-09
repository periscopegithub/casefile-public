import csv
import json
import math
from dataclasses import dataclass
from io import StringIO
from typing import Final, Literal, assert_never

from pydantic import JsonValue, TypeAdapter, ValidationError

from harbor.dataset_contracts import ParsedUpload, SourceRow

MAX_BYTES: Final = 2 * 1024 * 1024
MAX_ROWS: Final = 1000
MAX_FIELDS: Final = 100
JSON_ROWS: Final = TypeAdapter(list[dict[str, JsonValue]])
JSON_VALUE: Final = TypeAdapter(JsonValue)
csv.field_size_limit(MAX_BYTES)


@dataclass(frozen=True, slots=True)
class DatasetError(ValueError):
    message: str

    def __str__(self) -> str:
        return self.message


def unique_object(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise DatasetError(f"Duplicate JSON field: {key}")
        result[key] = value
    return result


def invalid_constant(value: str) -> JsonValue:
    raise DatasetError(f"Non-finite JSON number: {value}")


def finite_float(value: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise DatasetError("JSON numbers must be finite")
    return result


def parse_json(content: str) -> JsonValue:
    try:
        parsed = JSON_VALUE.validate_python(
            json.loads(
                content,
                object_pairs_hook=unique_object,
                parse_constant=invalid_constant,
                parse_float=finite_float,
            ),
            strict=True,
        )
        pending: list[JsonValue] = [parsed]
        while pending:
            value = pending.pop()
            match value:
                case str():
                    value.encode("utf-8")
                    if "\x00" in value:
                        raise DatasetError("NUL characters are not supported")
                case list():
                    pending.extend(value)
                case dict():
                    pending.extend(value.keys())
                    pending.extend(value.values())
                case int() | float() | bool() | None:
                    pass
                case unreachable:
                    assert_never(unreachable)
        return parsed
    except DatasetError:
        raise
    except (ValueError, RecursionError, UnicodeError) as exc:
        raise DatasetError("Malformed JSON or unsupported Unicode/number") from exc


def parse_upload(raw: bytes, format: Literal["csv", "json"]) -> ParsedUpload:
    if not raw or len(raw) > MAX_BYTES:
        raise DatasetError("Upload must contain 1 byte to 2 MiB")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DatasetError("Upload must be UTF-8") from exc
    if "\x00" in content:
        raise DatasetError("Binary content is not supported")
    rows: list[SourceRow] = []
    fields: list[str] = []
    match format:
        case "csv":
            reader = csv.reader(StringIO(content, newline=""), strict=True)
            try:
                fields = next(reader, [])
                if (
                    not fields
                    or any(not f.strip() for f in fields)
                    or len(set(fields)) != len(fields)
                ):
                    raise DatasetError("CSV needs a header with unique nonblank fields")
                for number, values in enumerate(reader, 1):
                    if len(values) != len(fields):
                        raise DatasetError(f"CSV row {number} does not match the header")
                    rows.append(
                        SourceRow(
                            number=number,
                            locator=f"CSV row {number + 1}",
                            values=dict(zip(fields, values, strict=True)),
                        )
                    )
                    if len(rows) > MAX_ROWS:
                        raise DatasetError("Upload exceeds 1,000 records")
            except csv.Error as exc:
                raise DatasetError("Malformed CSV") from exc
        case "json":
            try:
                values = JSON_ROWS.validate_python(parse_json(content), strict=True)
            except (json.JSONDecodeError, ValidationError, RecursionError) as exc:
                raise DatasetError("JSON must be an array of objects with finite values") from exc
            fields = list(dict.fromkeys(key for row in values for key in row))
            rows = [
                SourceRow(number=i + 1, locator=f"JSON /{i}", values=row)
                for i, row in enumerate(values)
            ]
        case unreachable:
            assert_never(unreachable)
    if not rows or len(rows) > MAX_ROWS:
        raise DatasetError("Upload requires 1–1,000 records")
    if not fields or len(fields) > MAX_FIELDS or any(not f.strip() or len(f) > 200 for f in fields):
        raise DatasetError("Upload requires 1–100 fields, with names up to 200 characters")
    return ParsedUpload(fields=fields, rows=rows)
