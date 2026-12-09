from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Final, TypeVar, assert_never

from harbor.ontology_contracts import (
    NAME_KEY,
    EndpointPair,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyAssertion,
    PropertyDefinition,
    PropertyKind,
    PropertyValue,
    SourceReference,
    ValueType,
)
from harbor.schemas import Evidence, Workspace

NAME_NOT_PROPERTY: Final = "An object's name is not one of its properties"
NAME_TEXT: Final = "An object's name must be text of 1 to 500 characters"
NAME_MAX: Final = 500


class OntologyError(ValueError):
    pass


def check_name(value: PropertyValue) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= NAME_MAX:
        raise OntologyError(NAME_TEXT)
    return value


def validate_value(kind: PropertyKind, value: PropertyValue) -> None:
    match kind:
        case "json":
            valid = type(value) in {dict, list}
        case "timestamp":
            valid = False
            if type(value) is str:
                try:
                    valid = datetime.fromisoformat(value).tzinfo is not None
                except ValueError:
                    valid = False
        case "text":
            valid = type(value) is str
        case "integer":
            valid = type(value) is int
        case "number":
            valid = type(value) in {int, float}
        case "boolean":
            valid = type(value) is bool
        case "date":
            valid = False
            if type(value) is str:
                try:
                    valid = date.fromisoformat(value).isoformat() == value
                except ValueError:
                    valid = False
        case unreachable:
            assert_never(unreachable)
    if not valid:
        raise OntologyError(f"Property requires {kind}")


TypeKey = tuple[str, int]
T = TypeVar("T", ObjectType, LinkType)
ValueTypes = Mapping[TypeKey, ValueType]


def check_properties(
    definitions: list[PropertyDefinition],
    values: Mapping[str, PropertyValue],
    value_types: ValueTypes | None,
) -> None:
    """Stored records (value_types=None) keep the kind check only: values that a later type
    version constrains are flagged as violations, never refused on restore or reset."""
    properties = {p.name: p for p in definitions}
    for name, value in values.items():
        if name not in properties:
            raise OntologyError(f"Unknown property: {name}")
        if value_types is None:
            if value is not None or not properties[name].nullable:
                validate_value(properties[name].kind, value)
            continue
        from harbor.type_changes import check_property

        check_property(properties[name], value, value_types)


def effective(definitions: Sequence[T], type_id: str) -> T | None:
    """The version that new records of a type use: always its latest."""
    found = [d for d in definitions if d.id == type_id]
    return max(found, key=lambda d: d.version) if found else None


def value_type_map(snapshot: OntologySnapshot) -> dict[TypeKey, ValueType]:
    return {(v.id, v.version): v for v in snapshot.value_types}


def validate_snapshot(snapshot: OntologySnapshot, workspace: Workspace) -> None:
    types = {(t.id, t.version): t for t in snapshot.object_types}
    link_types = {(t.id, t.version): t for t in snapshot.link_types}
    # A stored link stays valid when any version of its type allowed its endpoints: a pair
    # removed later flags the link instead of refusing the snapshot.
    pairs: dict[str, list[EndpointPair]] = {}
    for link_type in snapshot.link_types:
        pairs.setdefault(link_type.id, []).extend(link_type.allowed_pairs)
    widened = {
        key: t.model_copy(update={"allowed_pairs": pairs[t.id]}) for key, t in link_types.items()
    }
    # Likewise a stored null stays valid when any version of its type let the property be empty.
    nullable = {(t.id, p.name) for t in snapshot.object_types for p in t.properties if p.nullable}
    loosened = {
        key: t.model_copy(
            update={
                "properties": [
                    p.model_copy(update={"nullable": (t.id, p.name) in nullable})
                    for p in t.properties
                ]
            }
        )
        for key, t in types.items()
    }
    objects = {o.id: o for o in snapshot.objects}
    evidence = {e.id: e for e in workspace.evidence}
    if len(types) != len(snapshot.object_types) or len(link_types) != len(snapshot.link_types):
        raise OntologyError("Duplicate type version")
    for definition in snapshot.object_types:
        validate_object_type(definition)
    for records in [snapshot.objects, snapshot.assertions, snapshot.links]:
        if len({r.id for r in records}) != len(records):
            raise OntologyError("Duplicate record identifier")
    for obj in snapshot.objects:
        validate_object(obj, loosened, evidence)
    for assertion in snapshot.assertions:
        validate_assertion(assertion, objects.get(assertion.object_id), loosened, evidence)
    for link in snapshot.links:
        source, target = objects.get(link.source_id), objects.get(link.target_id)
        validate_link(link, source, target, widened, evidence)


def validate_object_type(definition: ObjectType) -> None:
    if len({p.name for p in definition.properties}) != len(definition.properties):
        raise OntologyError("Duplicate property definition")


def validate_object(
    obj: ObjectRecord,
    types: Mapping[TypeKey, ObjectType],
    evidence: Mapping[str, Evidence],
    value_types: ValueTypes | None = None,
) -> None:
    definition = types.get((obj.type_id, obj.type_version))
    if definition is None:
        raise OntologyError("Unknown object type version")
    if NAME_KEY in obj.properties:
        raise OntologyError(NAME_NOT_PROPERTY)
    check_properties(definition.properties, obj.properties, value_types)
    if obj.source is not None:
        validate_source(obj.source, evidence)


def validate_assertion(
    assertion: PropertyAssertion,
    obj: ObjectRecord | None,
    types: Mapping[TypeKey, ObjectType],
    evidence: Mapping[str, Evidence],
    value_types: ValueTypes | None = None,
) -> None:
    if obj is None:
        raise OntologyError("Assertion object is not in the graph")
    if assertion.property_name == NAME_KEY:
        check_name(assertion.value)
    else:
        properties = types[(obj.type_id, obj.type_version)].properties
        if all(p.name != assertion.property_name for p in properties):
            raise OntologyError("Unknown assertion property")
        check_properties(properties, {assertion.property_name: assertion.value}, value_types)
    if assertion.source is not None:
        validate_source(assertion.source, evidence)


def validate_link(
    link: LinkRecord,
    source: ObjectRecord | None,
    target: ObjectRecord | None,
    link_types: Mapping[TypeKey, LinkType],
    evidence: Mapping[str, Evidence],
    value_types: ValueTypes | None = None,
) -> None:
    definition = link_types.get((link.type_id, link.type_version))
    if definition is None or source is None or target is None:
        raise OntologyError("Unknown link type or endpoint")
    pair = EndpointPair(source=source.type_id, target=target.type_id)
    if pair not in definition.allowed_pairs:
        raise OntologyError("Link endpoint types are not permitted")
    check_properties(definition.properties, link.properties, value_types)
    if not set(link.evidence_ids) <= evidence.keys():
        raise OntologyError("Link source reference is unknown")
    if link.source is not None:
        validate_source(link.source, evidence)


def validate_reference(reference: SourceReference, workspace: Workspace) -> None:
    source = next((e for e in workspace.evidence if e.id == reference.evidence_id), None)
    validate_source(reference, {} if source is None else {source.id: source})


def validate_source(reference: SourceReference, evidence: Mapping[str, Evidence]) -> None:
    source = evidence.get(reference.evidence_id)
    if source is None or (
        source.version != reference.version
        or source.sha256 != reference.sha256
        or source.locator != reference.locator
        or not reference.quote.strip()
        or reference.quote not in source.content
    ):
        raise OntologyError("Invalid or unknown source reference")
