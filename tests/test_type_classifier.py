from collections.abc import Callable

import pytest

from harbor.ontology_contracts import (
    EndpointPair,
    Interface,
    LinkType,
    ObjectType,
    PropertyDefinition,
    TypeRef,
    ValueType,
)
from harbor.type_changes import classify

SHIPMENT = ObjectType(
    id="shipment",
    label="Shipment",
    properties=[
        PropertyDefinition(name="name", label="Name", kind="text"),
        PropertyDefinition(name="description", label="Description", kind="text"),
        PropertyDefinition(name="declared_crates", label="Declared crates", kind="integer"),
        PropertyDefinition(name="received_crates", label="Received crates", kind="integer"),
    ],
)
SHIPS = LinkType(
    id="ships",
    label="Ships",
    directional=True,
    allowed_pairs=[EndpointPair(source="organization", target="shipment")],
)
CRATES = ValueType(id="crate_count", label="Crate count", base="integer", minimum=0, maximum=100)
CRATES_2 = CRATES.model_copy(update={"version": 2, "maximum": 200})
CRATES_3 = CRATES.model_copy(update={"version": 3, "maximum": 50})
OTHER = ValueType(id="small_count", label="Small", base="integer", maximum=10)
CODE = ValueType(id="code", label="Code", base="text", pattern="[A-Z]+")
VALUE_TYPES = {(v.id, v.version): v for v in [CRATES, CRATES_2, CRATES_3, OTHER, CODE]}
PARTY = Interface(
    id="party",
    label="Party",
    properties=[PropertyDefinition(name="name", label="Name", kind="text")],
)
NEEDS_COUNTRY = Interface(
    id="located",
    label="Located",
    properties=[PropertyDefinition(name="country", label="Country", kind="text")],
)
INTERFACES = {(i.id, i.version): i for i in [PARTY, NEEDS_COUNTRY]}


def v2(definition: ObjectType | LinkType, **update: object) -> ObjectType | LinkType:
    return definition.model_copy(update={"version": definition.version + 1, **update})


def prop(index: int, **update: object) -> list[PropertyDefinition]:
    properties = list(SHIPMENT.properties)
    properties[index] = properties[index].model_copy(update=update)
    return properties


Case = tuple[ObjectType | LinkType | None, Callable[[], ObjectType | LinkType], str, str]
CASES: dict[str, Case] = {
    "new type id": (None, lambda: SHIPMENT, "compatible", ""),
    "label": (SHIPMENT, lambda: v2(SHIPMENT, label="Consignment"), "compatible", "label"),
    "description": (
        SHIPMENT,
        lambda: v2(SHIPMENT, description="Cargo"),
        "compatible",
        "description",
    ),
    "side labels": (SHIPS, lambda: v2(SHIPS, source_label="ships"), "compatible", "source_label"),
    "property label": (
        SHIPMENT,
        lambda: v2(SHIPMENT, properties=prop(2, label="Declared")),
        "compatible",
        "properties.2.label",
    ),
    "add property": (
        SHIPMENT,
        lambda: v2(
            SHIPMENT,
            properties=[
                *SHIPMENT.properties,
                PropertyDefinition(name="incoterm", label="Incoterm", kind="text"),
            ],
        ),
        "compatible",
        "properties.4",
    ),
    "deprecate property": (
        SHIPMENT,
        lambda: v2(SHIPMENT, properties=prop(1, deprecated=True)),
        "compatible",
        "properties.1.deprecated",
    ),
    "undeprecate property": (
        v2(SHIPMENT, properties=prop(1, deprecated=True)),
        lambda: SHIPMENT.model_copy(update={"version": 3}),
        "compatible",
        "properties.1.deprecated",
    ),
    "remove property": (
        SHIPMENT,
        lambda: v2(SHIPMENT, properties=SHIPMENT.properties[:3]),
        "refused",
        "properties",
    ),
    "reorder": (
        SHIPMENT,
        lambda: v2(SHIPMENT, properties=list(reversed(SHIPMENT.properties))),
        "compatible",
        "",
    ),
    "kind change": (
        SHIPMENT,
        lambda: v2(SHIPMENT, properties=prop(2, kind="text")),
        "refused",
        "properties.2.kind",
    ),
    "nullable to required": (
        v2(SHIPMENT, properties=prop(3, nullable=True)),
        lambda: SHIPMENT.model_copy(update={"version": 3}),
        "constraining",
        "properties.3.nullable",
    ),
    "required to nullable": (
        SHIPMENT,
        lambda: v2(SHIPMENT, properties=prop(3, nullable=True)),
        "compatible",
        "properties.3.nullable",
    ),
    "attach value type": (
        SHIPMENT,
        lambda: v2(SHIPMENT, properties=prop(3, value_type=TypeRef(id="crate_count", version=1))),
        "constraining",
        "properties.3.value_type",
    ),
    "detach value type": (
        v2(SHIPMENT, properties=prop(3, value_type=TypeRef(id="crate_count", version=1))),
        lambda: SHIPMENT.model_copy(update={"version": 3}),
        "compatible",
        "properties.3.value_type",
    ),
    "looser value type version": (
        v2(SHIPMENT, properties=prop(3, value_type=TypeRef(id="crate_count", version=1))),
        lambda: SHIPMENT.model_copy(
            update={
                "version": 3,
                "properties": prop(3, value_type=TypeRef(id="crate_count", version=2)),
            }
        ),
        "compatible",
        "properties.3.value_type",
    ),
    "tighter value type version": (
        v2(SHIPMENT, properties=prop(3, value_type=TypeRef(id="crate_count", version=1))),
        lambda: SHIPMENT.model_copy(
            update={
                "version": 3,
                "properties": prop(3, value_type=TypeRef(id="crate_count", version=3)),
            }
        ),
        "constraining",
        "properties.3.value_type",
    ),
    "different value type id": (
        v2(SHIPMENT, properties=prop(3, value_type=TypeRef(id="crate_count", version=1))),
        lambda: SHIPMENT.model_copy(
            update={
                "version": 3,
                "properties": prop(3, value_type=TypeRef(id="small_count", version=1)),
            }
        ),
        "constraining",
        "properties.3.value_type",
    ),
    "value type base mismatch": (
        SHIPMENT,
        lambda: v2(SHIPMENT, properties=prop(3, value_type=TypeRef(id="code", version=1))),
        "refused",
        "properties.3.value_type",
    ),
    "unknown value type": (
        SHIPMENT,
        lambda: v2(SHIPMENT, properties=prop(3, value_type=TypeRef(id="missing", version=1))),
        "refused",
        "properties.3.value_type",
    ),
    "add allowed pair": (
        SHIPS,
        lambda: v2(
            SHIPS,
            allowed_pairs=[*SHIPS.allowed_pairs, EndpointPair(source="person", target="shipment")],
        ),
        "compatible",
        "allowed_pairs.1",
    ),
    "remove allowed pair": (
        v2(
            SHIPS,
            allowed_pairs=[*SHIPS.allowed_pairs, EndpointPair(source="person", target="shipment")],
        ),
        lambda: SHIPS.model_copy(update={"version": 3}),
        "constraining",
        "allowed_pairs",
    ),
    "directional": (SHIPS, lambda: v2(SHIPS, directional=False), "refused", "directional"),
    "cardinality loosens": (
        v2(SHIPS, cardinality="one_to_one"),
        lambda: SHIPS.model_copy(update={"version": 3, "cardinality": "one_to_many"}),
        "compatible",
        "cardinality",
    ),
    "cardinality tightens": (
        SHIPS,
        lambda: v2(SHIPS, cardinality="one_to_many"),
        "constraining",
        "cardinality",
    ),
    "cardinality swaps": (
        v2(SHIPS, cardinality="one_to_many"),
        lambda: SHIPS.model_copy(update={"version": 3, "cardinality": "many_to_one"}),
        "constraining",
        "cardinality",
    ),
    "add link property": (
        SHIPS,
        lambda: v2(
            SHIPS, properties=[PropertyDefinition(name="shipped_on", label="Shipped", kind="date")]
        ),
        "compatible",
        "properties.0",
    ),
    "link property kind change": (
        v2(SHIPS, properties=[PropertyDefinition(name="shipped_on", label="Shipped", kind="date")]),
        lambda: SHIPS.model_copy(
            update={
                "version": 3,
                "properties": [PropertyDefinition(name="shipped_on", label="S", kind="text")],
            }
        ),
        "refused",
        "properties.0.kind",
    ),
    "implements conforming": (
        SHIPMENT,
        lambda: v2(SHIPMENT, implements=[TypeRef(id="party", version=1)]),
        "compatible",
        "implements.0",
    ),
    "implements not conforming": (
        SHIPMENT,
        lambda: v2(SHIPMENT, implements=[TypeRef(id="located", version=1)]),
        "refused",
        "implements.0",
    ),
    "remove implements": (
        v2(SHIPMENT, implements=[TypeRef(id="party", version=1)]),
        lambda: SHIPMENT.model_copy(update={"version": 3}),
        "compatible",
        "implements",
    ),
    "version not base plus one": (
        SHIPMENT,
        lambda: SHIPMENT.model_copy(update={"version": 3}),
        "refused",
        "version",
    ),
    "id changed": (SHIPMENT, lambda: v2(SHIPMENT, id="cargo"), "refused", "id"),
    "object to link": (
        SHIPMENT,
        lambda: SHIPS.model_copy(update={"id": "shipment", "version": 2}),
        "refused",
        "",
    ),
}


@pytest.mark.parametrize("name", list(CASES))
def test_rule_table(name: str) -> None:
    before, after, kind, path = CASES[name]
    result = classify(before, after(), value_types=VALUE_TYPES, interfaces=INTERFACES)
    assert result.kind == kind, result
    strongest = [r for r in result.reasons if r.kind == kind]
    if path or kind != "compatible":
        assert path in [r.path for r in strongest], result


def test_kind_change_names_its_rule_and_path() -> None:
    result = classify(
        SHIPMENT,
        v2(SHIPMENT, properties=prop(2, kind="text")),
        value_types=VALUE_TYPES,
        interfaces=INTERFACES,
    )
    refused = next(r for r in result.reasons if r.kind == "refused")
    assert (refused.path, refused.rule) == ("properties.2.kind", "kind")
    assert "declared_crates" in refused.message


def test_strongest_reason_wins() -> None:
    after = v2(
        SHIPMENT,
        label="Consignment",
        properties=prop(3, value_type=TypeRef(id="crate_count", version=1)),
    )
    result = classify(SHIPMENT, after, value_types=VALUE_TYPES, interfaces=INTERFACES)
    assert result.kind == "constraining"
    assert {r.kind for r in result.reasons} == {"compatible", "constraining"}
