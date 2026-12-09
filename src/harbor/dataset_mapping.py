import math
import re
from typing import Literal, assert_never

from harbor.dataset_contracts import Dataset, MappingRecipe
from harbor.dataset_parser import DatasetError, parse_json
from harbor.ontology import OntologyError, effective, validate_value, value_type_map
from harbor.ontology_contracts import (
    NAME_KEY,
    OntologySnapshot,
    PropertyDefinition,
    PropertyValue,
)
from harbor.type_changes import check_property


def validate_mapping(dataset: Dataset, recipe: MappingRecipe, ontology: OntologySnapshot) -> None:
    if not recipe.source_id_field.strip():
        raise DatasetError("Source ID field is required")
    if len(set(recipe.properties.values())) != len(recipe.properties):
        raise DatasetError("Multiple source fields cannot map to the same property")
    match dataset.kind:
        case "object":
            definition = next(
                (
                    t
                    for t in ontology.object_types
                    if (t.id, t.version) == (dataset.type_id, dataset.type_version)
                ),
                None,
            )
            if definition is None:
                raise DatasetError("Unknown object type version")
            if not recipe.display_name_field or recipe.source or recipe.target:
                raise DatasetError("Object mappings require a display name and no endpoints")
            if NAME_KEY in recipe.properties.values():
                raise DatasetError(
                    "An object's name comes from the display name field, not a property"
                )
            current = effective(ontology.object_types, dataset.type_id) or definition
            if not set(recipe.properties.values()) <= {p.name for p in current.properties}:
                raise DatasetError("Mapping contains unknown properties")
        case "relationship":
            link = next(
                (
                    t
                    for t in ontology.link_types
                    if (t.id, t.version) == (dataset.type_id, dataset.type_version)
                ),
                None,
            )
            if link is None:
                raise DatasetError("Unknown relationship type version")
            if recipe.source is None or recipe.target is None or recipe.display_name_field:
                raise DatasetError("Relationships require source and target dataset fields")
            current = effective(ontology.link_types, dataset.type_id) or link
            if recipe.properties and not current.properties:
                raise DatasetError(
                    "This link type declares no properties; explicitly ignore extras"
                )
            if not set(recipe.properties.values()) <= {p.name for p in current.properties}:
                raise DatasetError("Mapping contains unknown properties")
        case unreachable:
            assert_never(unreachable)


def retired_properties(
    dataset: Dataset, recipe: MappingRecipe, ontology: OntologySnapshot
) -> set[str]:
    current = (
        effective(ontology.object_types, dataset.type_id)
        if dataset.kind == "object"
        else effective(ontology.link_types, dataset.type_id)
    )
    retired = {p.name for p in current.properties if p.deprecated} if current else set()
    return set(recipe.properties.values()) & retired


def checked_value(
    value: PropertyValue,
    definition: PropertyDefinition,
    format: Literal["csv", "json"],
    ontology: OntologySnapshot,
) -> PropertyValue:
    converted = convert_value(value, definition, format)
    try:
        check_property(definition, converted, value_type_map(ontology))
    except OntologyError as exc:
        raise DatasetError(str(exc)) from exc
    return converted


def validate_fields(
    recipe: MappingRecipe, fields: list[str], consumed: frozenset[str] = frozenset()
) -> None:
    used = {recipe.source_id_field, *recipe.properties}
    if recipe.display_name_field:
        used.add(recipe.display_name_field)
    for endpoint in (recipe.source, recipe.target):
        if endpoint:
            used.add(endpoint.field)
    ignored = set(recipe.ignored_fields)
    if len(ignored) != len(recipe.ignored_fields) or used & ignored:
        raise DatasetError("Ignored fields must be unique and cannot also be mapped")
    if set(fields) - used - ignored - consumed:
        raise DatasetError("Upload has unmapped fields; map or explicitly ignore every field")
    required = {recipe.source_id_field}
    if recipe.display_name_field:
        required.add(recipe.display_name_field)
    required.update(endpoint.field for endpoint in (recipe.source, recipe.target) if endpoint)
    if required - set(fields):
        raise DatasetError("Required identity, display name or endpoint fields are absent")


def convert_value(
    value: PropertyValue, definition: PropertyDefinition, format: Literal["csv", "json"]
) -> PropertyValue:
    if value is None and definition.nullable:
        return None
    converted = value
    if format == "csv" and isinstance(value, str):
        match definition.kind:
            case "integer":
                if not re.fullmatch(r"[+-]?\d+", value):
                    raise DatasetError(f"{definition.name} requires an integer")
                try:
                    converted = int(value)
                except ValueError as exc:
                    raise DatasetError("Integer exceeds supported precision") from exc
            case "number":
                try:
                    converted = float(value)
                except ValueError as exc:
                    raise DatasetError(f"{definition.name} requires a number") from exc
                if not math.isfinite(converted):
                    raise DatasetError("Numbers must be finite")
            case "boolean":
                if value not in {"true", "false"}:
                    raise DatasetError("Boolean CSV values must be true or false")
                converted = value == "true"
            case "json":
                converted = parse_json(value)
            case "text" | "date" | "timestamp":
                converted = value
            case unreachable:
                assert_never(unreachable)
    if converted is None and definition.nullable:
        return None
    try:
        validate_value(definition.kind, converted)
    except OntologyError as exc:
        raise DatasetError(f"{definition.name}: {exc}") from exc
    return converted
