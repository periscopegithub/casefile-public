"""A bounded literal grammar for the Ontograph seed SQL; no SQL is ever executed."""

import math
import re
from dataclasses import dataclass
from typing import Final, assert_never

from pydantic import JsonValue, TypeAdapter, ValidationError

MAX_BYTES: Final = 2 * 1024 * 1024
MAX_ROWS: Final = 2000
_MAX_DEPTH: Final = 64
_JSON: Final = TypeAdapter(JsonValue)
_COMMENT: Final = re.compile(r"/\*|\*/")
_TOKEN: Final = re.compile(
    r"(?P<skip>\s+|--[^\r\n]*)"
    r"|(?P<string>'(?:[^']|'')*')"
    r'|(?P<identifier>"(?:[^"]|"")*")'
    r"|(?P<number>[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
    r"|(?P<word>[A-Za-z_][A-Za-z_0-9]*)"
    r"|(?P<symbol>::|[(),;\[\]])",
    re.DOTALL,
)


class SourceError(ValueError):
    """Malformed or out-of-budget source, with a character offset when known."""

    def __init__(self, reason: str, offset: int = 0) -> None:
        self.reason: str = reason
        self.offset: int = offset
        super().__init__(f"{reason} at character {offset}")


@dataclass(frozen=True, slots=True)
class _Token:
    text: str
    kind: str
    start: int
    end: int


def _json_literal(raw: str) -> JsonValue:
    try:
        value = _JSON.validate_json(raw)
    except ValidationError as exc:
        raise SourceError("Invalid JSONB literal") from exc
    pending: list[tuple[JsonValue, int]] = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if depth > _MAX_DEPTH:
            raise SourceError("JSONB nesting limit exceeded")
        match item:
            case float() as number:
                if not math.isfinite(number):
                    raise SourceError("Non-finite JSONB number")
            case list() as children:
                pending.extend((child, depth + 1) for child in children)
            case dict() as properties:
                pending.extend((child, depth + 1) for child in properties.values())
            case str() | int() | None:
                continue
            case unreachable:
                assert_never(unreachable)
    return value


class SqlCursor:
    """Mutable cursor consumes tokens once and retains original source offsets."""

    def __init__(self, text: str) -> None:
        self.text: str = text
        self.end: int = 0
        self.token: _Token = self._scan(0)

    def _scan(self, offset: int) -> _Token:
        position = offset
        while position < len(self.text):
            if self.text.startswith("/*", position):
                depth = 1
                position += 2
                while depth:
                    marker = _COMMENT.search(self.text, position)
                    if marker is None:
                        raise SourceError("Unterminated block comment", position)
                    depth += 1 if marker.group() == "/*" else -1
                    if depth > _MAX_DEPTH:
                        raise SourceError("Comment nesting limit exceeded", position)
                    position = marker.end()
                continue
            found = _TOKEN.match(self.text, position)
            if found is None or found.lastgroup is None:
                raise SourceError("Unsupported or unterminated token", position)
            position = found.end()
            if found.lastgroup != "skip":
                return _Token(found.group(), found.lastgroup, found.start(), position)
        return _Token("", "eof", position, position)

    def take(self) -> _Token:
        token = self.token
        self.end = token.end
        self.token = self._scan(token.end)
        return token

    def accept(self, text: str) -> bool:
        if self.token.text.upper() == text:
            self.take()
            return True
        return False

    def require(self, text: str) -> None:
        if not self.accept(text):
            raise SourceError(f"Expected {text}", self.token.start)

    def identifier(self) -> str:
        if self.token.kind != "identifier":
            raise SourceError("Expected quoted identifier", self.token.start)
        return self.take().text[1:-1].replace('""', '"')

    def identifiers(self) -> list[str]:
        result = [self.identifier()]
        while self.accept(","):
            result.append(self.identifier())
        return result

    def value(self, depth: int = 0) -> JsonValue:
        if depth > _MAX_DEPTH:
            raise SourceError("Array nesting limit exceeded", self.token.start)
        if self.accept("ARRAY"):
            self.require("[")
            values: list[JsonValue] = []
            if not self.accept("]"):
                values.append(self.value(depth + 1))
                while self.accept(","):
                    values.append(self.value(depth + 1))
                self.require("]")
            return values
        if self.token.kind == "string":
            value = self.take().text[1:-1].replace("''", "'")
            if self.accept("::"):
                if self.accept("JSONB"):
                    return _json_literal(value)
                self.require("TEXT")
                self.require("[")
                self.require("]")
                if value != "{}":
                    raise SourceError("Only empty cast text arrays are supported", self.end)
                return []
            return value
        if self.accept("NULL"):
            return None
        if self.accept("TRUE"):
            return True
        if self.accept("FALSE"):
            return False
        if self.token.kind == "number":
            token = self.take()
            if len(token.text) > 1000:
                raise SourceError("Numeric literal length limit exceeded", token.start)
            if re.search(r"[.eE]", token.text):
                number = float(token.text)
                if not math.isfinite(number):
                    raise SourceError("Non-finite number", token.start)
                return number
            return int(token.text)
        raise SourceError("Expected data literal", self.token.start)
