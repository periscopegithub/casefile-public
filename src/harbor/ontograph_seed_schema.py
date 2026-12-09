"""The curated types old Ontograph's seed maps onto (plan D13), and their value kinds."""

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final

from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter

from harbor.ontograph_seed_source import SourceRow
from harbor.ontology import OntologyError
from harbor.ontology_contracts import (
    NAME_KEY,
    EndpointPair,
    LinkType,
    ObjectType,
    OntologySnapshot,
    PropertyDefinition,
    PropertyKind,
    PropertyValue,
)
from harbor.schemas import Workspace

TYPE_MAP: Final[Mapping[str, str]] = MappingProxyType(
    {
        "Person": "person",
        "Organization": "organization",
        "Vehicle": "vehicle",
        "Account": "account",
        "Phone": "phone",
        "Address": "address",
        "Case": "case_record",
        "Text": "text",
    }
)
TABLE_MAP: Final[Mapping[str, str]] = MappingProxyType(
    {
        **{key: value for key, value in TYPE_MAP.items() if key not in {"Case", "Text"}},
        "cases": "case_record",
        "texts": "text",
    }
)
TYPE_ORDER: Final = (
    "person",
    "organization",
    "vehicle",
    "account",
    "phone",
    "address",
    "case_record",
    "text",
)
NAME_COLUMNS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "person": NAME_KEY,
        "organization": NAME_KEY,
        "vehicle": "licensePlate",
        "account": "accountNumber",
        "phone": "number",
        "address": "street",
        "case_record": "title",
        "text": "subject",
    }
)
DROPPED_COLUMNS: Final = frozenset({"id", "createdAt", "updatedAt", "embedding"})
LINK_PROPERTIES: Final[tuple[PropertyDefinition, ...]] = tuple(
    PropertyDefinition(name=name, label=label, kind="text", nullable=True)
    for name, label in (("duration", "Duration"), ("amount", "Amount"), ("currency", "Currency"))
)
_LABELS: Final = {
    "person": "Person",
    "organization": "Organization",
    "vehicle": "Vehicle",
    "account": "Account",
    "phone": "Phone",
    "address": "Address",
    "case_record": "Case",
    "text": "Text",
}
_PropertyRow = tuple[str, str, PropertyKind, bool]
_PROPERTIES: Final[Mapping[str, tuple[_PropertyRow, ...]]] = MappingProxyType(
    {
        "person": (
            ("dateOfBirth", "Date of Birth", "date", True),
            ("nationality", "Nationality", "text", True),
            ("gender", "Gender", "text", True),
            ("aliases", "Aliases", "json", False),
            ("idType", "ID Type", "text", True),
            ("idNumber", "ID Number", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
            ("alias", "Alias", "text", True),
        ),
        "organization": (
            ("orgType", "Type", "text", True),
            ("jurisdiction", "Jurisdiction", "text", True),
            ("registrationNumber", "Reg #", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ),
        "vehicle": (
            ("make", "Make", "text", False),
            ("model", "Model", "text", False),
            ("year", "Year", "integer", False),
            ("vin", "VIN", "text", False),
            ("color", "Color", "text", True),
            ("licensePlate", "License Plate", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ),
        "account": (
            ("accountNumber", "Account #", "text", False),
            ("institution", "Institution", "text", False),
            ("accountType", "Type", "text", True),
            ("currency", "Currency", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ),
        "phone": (
            ("number", "Number", "text", False),
            ("carrier", "Carrier", "text", True),
            ("phoneType", "Type", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ),
        "address": (
            ("street", "Street", "text", False),
            ("city", "City", "text", False),
            ("state", "State", "text", True),
            ("postalCode", "Postal Code", "text", True),
            ("country", "Country", "text", False),
            ("addressType", "Address Type", "text", True),
            ("geoX", "Longitude", "number", True),
            ("geoY", "Latitude", "number", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
        ),
        "case_record": (
            ("title", "Title", "text", False),
            ("caseNumber", "Case #", "text", True),
            ("status", "Status", "text", False),
            ("description", "Description", "text", True),
            ("openedAt", "Opened", "date", True),
            ("closedAt", "Closed At", "date", True),
            ("incidents", "Incidents", "json", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
            ("classification", "Classification", "text", True),
        ),
        "text": (
            ("content", "Content", "text", False),
            ("source", "Source", "text", True),
            ("timestamp", "Timestamp", "timestamp", True),
            ("textDate", "Text Date", "date", True),
            ("time", "Time", "text", True),
            ("subject", "Subject", "text", True),
            ("notes", "Notes", "text", True),
            ("properties", "Properties", "json", True),
            ("classification", "Classification", "text", True),
        ),
    }
)
_DEFINITIONS: Final[Mapping[str, Mapping[str, PropertyDefinition]]] = MappingProxyType(
    {
        type_id: MappingProxyType(
            {
                name: PropertyDefinition(name=name, label=label, kind=kind, nullable=nullable)
                for name, label, kind, nullable in rows
            }
        )
        for type_id, rows in _PROPERTIES.items()
    }
)
_TEXT: Final = TypeAdapter(str, config=ConfigDict(strict=True))
_NOT_SLUG: Final = re.compile(r"[^a-z0-9]+")


class SeedMappingError(OntologyError):
    def __init__(self, reason: str, identifier: str) -> None:
        self.reason = reason
        self.identifier = identifier
        super().__init__(f"{reason}: {identifier}")


class SourceFields(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="ignore")
    id: str


class RegistryFields(SourceFields):
    label: str
    sourceTypes: list[str]
    targetTypes: list[str]
    isDirectional: bool
    description: str | None = None


class EdgeFields(SourceFields):
    sourceId: str
    sourceType: str
    targetId: str
    targetType: str
    label: str
    isDirectional: bool
    source: str
    sourceDate: str | None = None
    securityLevel: int | None = None
    reference: str | None = None
    properties: dict[str, JsonValue] | None = None


class AttributeFields(SourceFields):
    entityId: str
    entityType: str
    attributeName: str
    value: JsonValue
    source: str
    sourceDate: str | None = None
    securityLevel: int | None = None


def object_types() -> list[ObjectType]:
    return [
        ObjectType(
            id=type_id, label=_LABELS[type_id], properties=list(_DEFINITIONS[type_id].values())
        )
        for type_id in TYPE_ORDER
    ]


def property_definition(type_id: str, name: str) -> PropertyDefinition | None:
    return _DEFINITIONS.get(type_id, {}).get(name)


def property_names(type_id: str) -> tuple[str, ...]:
    return tuple(_DEFINITIONS[type_id])


def _instant(value: JsonValue) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def utc_date(value: str) -> str | None:
    instant = _instant(value)
    return None if instant is None else instant.astimezone(UTC).date().isoformat()


def _kind(type_id: str, name: str) -> PropertyKind | None:
    if name == NAME_KEY and NAME_COLUMNS.get(type_id) == NAME_KEY:
        return "text"
    definition = property_definition(type_id, name)
    return None if definition is None else definition.kind


def _converted(kind: PropertyKind | None, value: JsonValue) -> tuple[bool, PropertyValue]:
    match kind:
        case "date" if isinstance(value, str) and (day := utc_date(value)) is not None:
            return True, day
        case "timestamp" if isinstance(value, str) and _instant(value) is not None:
            return True, value
        case "integer" if type(value) is int:
            return True, value
        case "number" if type(value) is int or type(value) is float:
            return True, float(value)
        case "json" if isinstance(value, list | dict):
            return True, value
        case "text" if isinstance(value, str):
            return True, value
        case _:
            return False, None


def convert(type_id: str, name: str, value: JsonValue) -> PropertyValue:
    fits, converted = _converted(_kind(type_id, name), value)
    if not fits:
        raise SeedMappingError("Value does not fit its property", f"{type_id}.{name}")
    return converted


def link_type_id(label: str) -> str:
    return _NOT_SLUG.sub("_", label.lower()).strip("_")


def field_text(row: SourceRow, field: str) -> str:
    return _TEXT.validate_python(row.values.get(field))


def mapped_type(name: str) -> str:
    mapped = TYPE_MAP.get(name)
    if mapped is None:
        raise SeedMappingError("Unknown entity type", name)
    return mapped


def link_type(row: SourceRow) -> LinkType:
    fields = RegistryFields.model_validate(row.values)
    return LinkType(
        id=link_type_id(fields.label),
        label=fields.label,
        directional=fields.isDirectional,
        allowed_pairs=[
            EndpointPair(source=mapped_type(source), target=mapped_type(target))
            for source in fields.sourceTypes
            for target in fields.targetTypes
        ],
        properties=list(LINK_PROPERTIES),
        description=fields.description or "",
    )


def _check_properties(
    type_id: str, imported: list[PropertyDefinition], stored: list[PropertyDefinition]
) -> None:
    known = {p.name: p for p in stored}
    for prop in imported:
        match = known.get(prop.name)
        if match is None:
            raise SeedMappingError(
                "Imported property is not in the existing type", f"{type_id}.{prop.name}"
            )
        if match.kind != prop.kind:
            raise SeedMappingError(
                "Imported property kind differs from the existing type", f"{type_id}.{prop.name}"
            )


def adopt_existing_types(candidate: Workspace, existing: OntologySnapshot | None) -> Workspace:
    """Map the seed onto the workspace's own type versions when a type id already exists.

    The seed otherwise brings v1 of every type, which would conflict with a later version.
    """
    ontology = candidate.ontology
    if ontology is None or existing is None:
        return candidate
    object_types: list[ObjectType] = []
    stamps: dict[str, int] = {}
    for curated in ontology.object_types:
        stored = [t for t in existing.object_types if t.id == curated.id]
        if not stored:
            object_types.append(curated)
            continue
        current = max(stored, key=lambda t: t.version)
        _check_properties(curated.id, curated.properties, current.properties)
        object_types += sorted(stored, key=lambda t: t.version)
        stamps[curated.id] = current.version
    link_types: list[LinkType] = []
    link_stamps: dict[str, int] = {}
    for curated in ontology.link_types:
        stored_links = [t for t in existing.link_types if t.id == curated.id]
        if not stored_links:
            link_types.append(curated)
            continue
        current_link = max(stored_links, key=lambda t: t.version)
        _check_properties(curated.id, curated.properties, current_link.properties)
        link_types += sorted(stored_links, key=lambda t: t.version)
        link_stamps[curated.id] = current_link.version
    adopted = ontology.model_copy(
        update={
            "object_types": object_types,
            "link_types": link_types,
            "objects": [
                o.model_copy(update={"type_version": stamps.get(o.type_id, o.type_version)})
                for o in ontology.objects
            ],
            "links": [
                link.model_copy(
                    update={"type_version": link_stamps.get(link.type_id, link.type_version)}
                )
                for link in ontology.links
            ],
            "value_types": existing.value_types,
            "interfaces": existing.interfaces,
        }
    )
    return candidate.model_copy(update={"ontology": adopted})
