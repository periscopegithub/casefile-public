from collections.abc import Sequence
from datetime import date
from hashlib import sha256
from typing import Final

from harbor.ids import stable_id
from harbor.ontograph_seed_schema import (
    DROPPED_COLUMNS,
    NAME_COLUMNS,
    TABLE_MAP,
    AttributeFields,
    EdgeFields,
    SeedMappingError,
    convert,
    field_text,
    property_definition,
    property_names,
    utc_date,
)
from harbor.ontograph_seed_source import ONTOGRAPH_SEED, SourceRow, SourceSnapshot, source_id_for
from harbor.ontology import check_name
from harbor.ontology_contracts import (
    NAME_KEY,
    LinkRecord,
    LinkType,
    ObjectRecord,
    PropertyAssertion,
    SourceReference,
)
from harbor.ontology_writes import canonical
from harbor.schemas import Evidence
from harbor.source_policy import primary

RAW_FILE: Final = "seed-cloud.sql"
_ID_PREFIX: Final = "ontograph-seed"
_SOURCED_TABLES: Final = frozenset({"attribute_values", "Edge", "texts"})


def row_source(row: SourceRow) -> str:
    if row.table not in _SOURCED_TABLES:
        return ONTOGRAPH_SEED
    label = field_text(row, "source")
    source_id = source_id_for(label)
    if source_id is None:
        raise SeedMappingError("Unknown data source", label)
    return source_id


def base_source(row: SourceRow) -> str:
    return row_source(row) if row.table == "texts" else ONTOGRAPH_SEED


def occurred_at(row: SourceRow) -> str:
    for key in ("textDate", "timestamp", "sourceDate", "createdAt", "updatedAt"):
        if row.values.get(key) is not None:
            return field_text(row, key)
    return ""


def row_evidence(row: SourceRow) -> Evidence:
    identifier = field_text(row, "id")
    digest = sha256(row.statement.encode()).hexdigest()
    return Evidence(
        id=f"JD-{identifier}",
        title=f"Synthetic seed export: {row.table} {identifier}",
        kind="text",
        content=row.statement,
        occurred_at=occurred_at(row),
        sha256=digest,
        file_sha256=digest,
        locator=f"{RAW_FILE}#{row.locator}",
        data_source_id=row_source(row),
    )


def text_evidence(row: SourceRow, neighbors: list[str]) -> Evidence:
    content = field_text(row, "content")
    identifier = field_text(row, "id")
    digest = sha256(content.encode()).hexdigest()
    return Evidence(
        id=f"JD-TEXT-{identifier}",
        title=field_text(row, "subject"),
        kind="text",
        content=content,
        occurred_at=occurred_at(row),
        entity_ids=neighbors,
        sha256=digest,
        file_sha256=digest,
        locator=f"{RAW_FILE}#{row.locator}:content",
        data_source_id=row_source(row),
    )


def snapshot_evidence(snapshot: SourceSnapshot) -> Evidence:
    digest = sha256(snapshot.raw_sql.encode()).hexdigest()
    return Evidence(
        id="JD-SNAPSHOT",
        title="Synthetic seed export: seed-cloud.sql",
        kind="text",
        content=snapshot.raw_sql,
        occurred_at="",
        sha256=digest,
        file_sha256=digest,
        locator=RAW_FILE,
        data_source_id=ONTOGRAPH_SEED,
    )


def reference(evidence: Evidence) -> SourceReference:
    return SourceReference(
        evidence_id=evidence.id,
        version=evidence.version,
        sha256=evidence.sha256,
        locator=evidence.locator,
        quote=evidence.content[:1500],
    )


def _known_property(type_id: str, name: str) -> bool:
    if name == NAME_KEY and NAME_COLUMNS[type_id] == NAME_KEY:
        return True
    return property_definition(type_id, name) is not None


def _source_date(value: str | None, identifier: str) -> date | None:
    if value is None:
        return None
    day = utc_date(value)
    if day is None:
        raise SeedMappingError("Source date is not a time", identifier)
    return date.fromisoformat(day)


def _iso_date(value: str | None, identifier: str) -> str | None:
    day = _source_date(value, identifier)
    return None if day is None else day.isoformat()


def attribute_candidate(row: SourceRow, evidence: Evidence, type_id: str) -> PropertyAssertion:
    fields = AttributeFields.model_validate(row.values)
    if not _known_property(type_id, fields.attributeName):
        raise SeedMappingError("Unknown attribute", f"{type_id}.{fields.attributeName}")
    return PropertyAssertion(
        id=fields.id,
        object_id=fields.entityId,
        property_name=fields.attributeName,
        value=convert(type_id, fields.attributeName, fields.value),
        source=reference(evidence),
        metadata=row.values,
        data_source_id=row_source(row),
        source_date=_source_date(fields.sourceDate, fields.id),
        security_level=fields.securityLevel,
    )


def base_candidates(
    row: SourceRow, evidence: Evidence, attributes: Sequence[PropertyAssertion]
) -> list[PropertyAssertion]:
    type_id = TABLE_MAP[row.table]
    object_id = field_text(row, "id")
    given = {(a.property_name, canonical(a.value)) for a in attributes}
    candidates: list[PropertyAssertion] = []
    for column, raw in row.values.items():
        if column in DROPPED_COLUMNS or raw is None:
            continue
        if not _known_property(type_id, column):
            raise SeedMappingError("Unknown column", f"{type_id}.{column}")
        value = convert(type_id, column, raw)
        if (column, canonical(value)) in given:
            continue
        candidates.append(
            PropertyAssertion(
                id=stable_id(_ID_PREFIX, "value", object_id, column),
                object_id=object_id,
                property_name=column,
                value=value,
                source=reference(evidence),
                data_source_id=base_source(row),
            )
        )
    return candidates


def name_copies(
    type_id: str,
    object_id: str,
    candidates: Sequence[PropertyAssertion],
    row: SourceRow,
    evidence: Evidence,
) -> list[PropertyAssertion]:
    column = NAME_COLUMNS[type_id]
    named = [c for c in candidates if c.property_name == column]
    if named and column == NAME_KEY:
        return []
    if named:
        return [
            PropertyAssertion(
                id=stable_id(_ID_PREFIX, "name", candidate.id),
                object_id=object_id,
                property_name=NAME_KEY,
                value=candidate.value,
                source=candidate.source,
                data_source_id=candidate.data_source_id,
                source_date=candidate.source_date,
                security_level=candidate.security_level,
            )
            for candidate in named
        ]
    return [
        PropertyAssertion(
            id=stable_id(_ID_PREFIX, "name", object_id),
            object_id=object_id,
            property_name=NAME_KEY,
            value=object_id,
            source=reference(evidence),
            data_source_id=base_source(row),
        )
    ]


def object_record(
    row: SourceRow, evidence: Evidence, candidates: Sequence[PropertyAssertion]
) -> ObjectRecord:
    type_id = TABLE_MAP[row.table]
    keyed: dict[str, list[PropertyAssertion]] = {}
    for candidate in candidates:
        keyed.setdefault(candidate.property_name, []).append(candidate)
    name = primary(keyed[NAME_KEY], {})
    chosen = {key: primary(keyed[key], {}) for key in property_names(type_id) if key in keyed}
    description = next(
        (field_text(row, key) for key in ("description", "notes") if row.values.get(key)), ""
    )
    return ObjectRecord(
        id=field_text(row, "id"),
        type_id=type_id,
        name=check_name(name.value),
        name_source_id=name.data_source_id,
        description=description,
        description_source_id=base_source(row) if description else "",
        properties={key: c.value for key, c in chosen.items()},
        property_sources={key: c.data_source_id for key, c in chosen.items()},
        source=reference(evidence),
    )


def link_record(row: SourceRow, evidence: Evidence, definition: LinkType) -> LinkRecord:
    fields = EdgeFields.model_validate(row.values)
    if fields.isDirectional != definition.directional:
        raise SeedMappingError("Link direction mismatch", fields.id)
    return LinkRecord(
        id=fields.id,
        type_id=definition.id,
        source_id=fields.sourceId,
        target_id=fields.targetId,
        evidence_ids=[evidence.id],
        source=reference(evidence),
        metadata={
            "sourceDate": _iso_date(fields.sourceDate, fields.id),
            "securityLevel": fields.securityLevel,
            "reference": fields.reference,
            "isDirectional": fields.isDirectional,
        },
        properties=dict(fields.properties or {}),
        data_source_id=row_source(row),
    )
