"""Typed rows, provenance and data sources of old Ontograph's MIT-licensed seed export."""

from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
from typing import Final

from pydantic import BaseModel, ConfigDict, JsonValue

from harbor.ontograph_seed_sql import MAX_BYTES, MAX_ROWS, SourceError, SqlCursor
from harbor.org_rules import seed_source_id

__all__ = [
    "AGENCIES",
    "ONTOGRAPH_SEED",
    "SEED_LABEL",
    "SEED_SOURCES",
    "SEED_SOURCE_IDS",
    "TEXT_CATEGORIES",
    "SeedSource",
    "SourceError",
    "SourceRow",
    "SourceSnapshot",
    "bundled_snapshot",
    "parse_snapshot",
    "source_id_for",
]

AGENCIES: Final = (
    "CNB Surveillance",
    "CNB Informant",
    "ICA",
    "MAS Tip-off",
    "SPF",
    "Interpol Red Notice",
    "OSINT",
)
TEXT_CATEGORIES: Final = (
    "cnb-intercept",
    "spf-surveillance",
    "mas-str",
    "interpol-alert",
    "cnb-informant",
    "ica-intelligence",
    "forensic-report",
)
SEED_LABEL: Final = "Ontograph seed"


@dataclass(frozen=True, slots=True)
class SeedSource:
    id: str
    label: str
    text_category: bool


SEED_SOURCES: Final[tuple[SeedSource, ...]] = (
    *(SeedSource(seed_source_id(label), label, False) for label in AGENCIES),
    SeedSource(seed_source_id(SEED_LABEL), SEED_LABEL, False),
    *(
        SeedSource(seed_source_id(label, text_category=True), label, True)
        for label in TEXT_CATEGORIES
    ),
)
SEED_SOURCE_IDS: Final[frozenset[str]] = frozenset(source.id for source in SEED_SOURCES)
ONTOGRAPH_SEED: Final = seed_source_id(SEED_LABEL)
_EXPORT_LABELS: Final = {
    source.label: source.id for source in SEED_SOURCES if source.label != SEED_LABEL
}


def source_id_for(label: str) -> str | None:
    """The id of an export source label (an agency or a text category), else None."""
    return _EXPORT_LABELS.get(label)


_COLUMNS: Final = {
    "Person": frozenset(
        (
            "id",
            "name",
            "dateOfBirth",
            "nationality",
            "gender",
            "aliases",
            "idType",
            "idNumber",
            "notes",
            "properties",
            "createdAt",
            "updatedAt",
        )
    ),
    "Organization": frozenset(
        (
            "id",
            "name",
            "orgType",
            "jurisdiction",
            "registrationNumber",
            "notes",
            "properties",
            "createdAt",
            "updatedAt",
        )
    ),
    "Address": frozenset(
        (
            "id",
            "street",
            "city",
            "state",
            "postalCode",
            "country",
            "addressType",
            "geoX",
            "geoY",
            "notes",
            "properties",
            "createdAt",
            "updatedAt",
        )
    ),
    "Vehicle": frozenset(
        (
            "id",
            "make",
            "model",
            "year",
            "vin",
            "color",
            "licensePlate",
            "notes",
            "properties",
            "createdAt",
            "updatedAt",
        )
    ),
    "Phone": frozenset(
        ("id", "number", "carrier", "phoneType", "notes", "properties", "createdAt", "updatedAt")
    ),
    "Account": frozenset(
        (
            "id",
            "accountNumber",
            "institution",
            "accountType",
            "currency",
            "notes",
            "properties",
            "createdAt",
            "updatedAt",
        )
    ),
    "cases": frozenset(
        (
            "id",
            "title",
            "caseNumber",
            "status",
            "description",
            "openedAt",
            "closedAt",
            "incidents",
            "notes",
            "properties",
            "createdAt",
            "updatedAt",
        )
    ),
    "texts": frozenset(
        (
            "id",
            "content",
            "source",
            "timestamp",
            "textDate",
            "time",
            "subject",
            "notes",
            "properties",
            "createdAt",
            "updatedAt",
        )
    ),
    "Edge": frozenset(
        (
            "id",
            "sourceId",
            "sourceType",
            "targetId",
            "targetType",
            "label",
            "isDirectional",
            "source",
            "sourceDate",
            "securityLevel",
            "reference",
            "properties",
            "createdAt",
            "updatedAt",
        )
    ),
    "attribute_values": frozenset(
        (
            "id",
            "entityId",
            "entityType",
            "attributeName",
            "value",
            "source",
            "sourceDate",
            "securityLevel",
            "createdAt",
        )
    ),
    "edge_type_definitions": frozenset(
        (
            "id",
            "label",
            "sourceTypes",
            "targetTypes",
            "isDirectional",
            "description",
            "createdAt",
            "updatedAt",
        )
    ),
}
_TRUNCATE_TABLES: Final = [
    "Edge",
    "attribute_values",
    "texts",
    "Account",
    "Phone",
    "Vehicle",
    "Address",
    "Organization",
    "cases",
    "Person",
    "edge_type_definitions",
]


class SourceRow(BaseModel):
    """One source tuple; locator uses zero-based character offset and one-based tuple number."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    table: str
    values: dict[str, JsonValue]
    locator: str
    statement: str


class SourceSnapshot(BaseModel):
    """Source-order rows, byte digest, and the complete original UTF-8 SQL."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    sha256: str
    rows: list[SourceRow]
    raw_sql: str


def _insert(cursor: SqlCursor, remaining: int) -> list[SourceRow]:
    start = cursor.token.start
    cursor.require("INSERT")
    cursor.require("INTO")
    table = cursor.identifier()
    if table not in _COLUMNS:
        raise SourceError("Unknown table", start)
    cursor.require("(")
    columns = cursor.identifiers()
    if len(set(columns)) != len(columns) or not set(columns) <= _COLUMNS[table]:
        raise SourceError("Unknown or duplicate column", start)
    cursor.require(")")
    cursor.require("VALUES")
    pending: list[dict[str, JsonValue]] = []
    while True:
        if len(pending) >= remaining:
            raise SourceError("Row limit exceeded", cursor.token.start)
        cursor.require("(")
        values: dict[str, JsonValue] = {}
        for index, column in enumerate(columns):
            if index:
                cursor.require(",")
            values[column] = cursor.value()
        cursor.require(")")
        pending.append(values)
        if not cursor.accept(","):
            break
    cursor.require(";")
    statement = cursor.text[start : cursor.end]
    return [
        SourceRow(
            table=table, values=values, locator=f"char:{start}:row:{index}", statement=statement
        )
        for index, values in enumerate(pending, start=1)
    ]


def parse_snapshot(raw: bytes) -> SourceSnapshot:
    """Parse at most 2 MiB and 2,000 rows; ignore only the export's exact TRUNCATE form."""
    if len(raw) > MAX_BYTES:
        raise SourceError("Input byte limit exceeded")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SourceError("Source must be UTF-8", exc.start) from exc
    if "\x00" in text:
        raise SourceError("NUL is not supported")
    cursor = SqlCursor(text)
    rows: list[SourceRow] = []
    while cursor.token.text:
        if cursor.accept("TRUNCATE"):
            if cursor.identifiers() != _TRUNCATE_TABLES:
                raise SourceError("Only the exported TRUNCATE is allowed", cursor.end)
            cursor.require("CASCADE")
            cursor.require(";")
        else:
            rows.extend(_insert(cursor, MAX_ROWS - len(rows)))
    return SourceSnapshot(sha256=sha256(raw).hexdigest(), rows=rows, raw_sql=text)


def bundled_snapshot() -> SourceSnapshot:
    """Read the bundled MIT snapshot as data without opening any database connection."""
    resource = files("harbor").joinpath("data", "ontograph-seed", "seed-cloud.sql")
    with resource.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    return parse_snapshot(raw)
