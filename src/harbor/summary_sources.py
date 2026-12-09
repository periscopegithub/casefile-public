import csv
import json
from io import StringIO
from typing import Literal, assert_never


def row_quotes(raw: bytes, format: Literal["csv", "json"]) -> dict[int, str]:
    """Locate exact excerpts after the upload parser has validated the bytes."""
    text = raw.decode("utf-8-sig")
    quotes: dict[int, str] = {}
    match format:
        case "csv":
            lines = StringIO(text, newline="").readlines()
            reader = csv.reader(StringIO(text, newline=""), strict=True)
            next(reader)
            start = reader.line_num
            for index, _ in enumerate(reader, 1):
                quotes[index] = "".join(lines[start : reader.line_num])[:1500]
                start = reader.line_num
        case "json":
            decoder = json.JSONDecoder()
            cursor = text.index("[") + 1
            index = 1
            while cursor < len(text):
                while cursor < len(text) and (text[cursor].isspace() or text[cursor] == ","):
                    cursor += 1
                if cursor >= len(text) or text[cursor] == "]":
                    break
                _, end = decoder.raw_decode(text, cursor)
                quotes[index] = text[cursor:end][:1500]
                index += 1
                cursor = end
        case unreachable:
            assert_never(unreachable)
    return quotes
