from typing import Any

import pytest
from pydantic import ValidationError
from type_change_support import EMPLOYED, ORGANIZATION, PERSON, SHIPMENT

from harbor.action_contracts import ActionTypeDefinition, DefinitionError
from harbor.action_registry import BUILTINS
from harbor.ontology_contracts import EndpointPair, LinkType, PropertyDefinition
from harbor.trigger_contracts import TriggerDefinition, validate_trigger

SHIPS = LinkType(
    id="ships",
    label="Ships",
    directional=True,
    allowed_pairs=[EndpointPair(source="organization", target="shipment")],
)
RETIRED = SHIPMENT.model_copy(
    update={
        "version": 2,
        "properties": [
            *SHIPMENT.properties[:3],
            PropertyDefinition(
                name="received_crates", label="Received", kind="integer", deprecated=True
            ),
        ],
    }
)
OBJECTS = {"shipment": SHIPMENT, "organization": ORGANIZATION, "person": PERSON}
LINKS = {"employed": EMPLOYED, "ships": SHIPS}
REVIEW = ActionTypeDefinition.model_validate(
    {
        "id": "review_shipment",
        "label": "Review shipment",
        "parameters": [
            {"name": "shipment", "label": "Shipment", "kind": "object"},
            {"name": "note", "label": "Note", "kind": "text", "required": False},
        ],
        "edits": [{"op": "create_task", "title": "Review shipment"}],
        "review": "automatic",
    }
)
RETIRE = ActionTypeDefinition.model_validate(
    {
        "id": "retire_shipping",
        "label": "Retire shipping link",
        "parameters": [{"name": "link", "label": "Link", "kind": "link"}],
        "edits": [{"op": "retire_link", "link": "$link"}],
        "evidence": {"min_sources": 1, "quote_required": True},
    }
)


def trigger(**update: Any) -> TriggerDefinition:
    base: dict[str, Any] = {
        "id": "flag_high_value",
        "label": "Flag high-value shipments",
        "watch": {
            "kind": "base",
            "types": ["shipment"],
            "filters": [{"property": "declared_crates", "op": "range", "gte": 100}],
        },
        "condition": {"kind": "enters_set"},
        "effect": {
            "action": "review_shipment",
            "title": "Review high-value shipment",
            "parameters": {"shipment": "$object"},
        },
    }
    return TriggerDefinition.model_validate(base | update)


def refusal(
    definition: TriggerDefinition,
    action: ActionTypeDefinition | None = REVIEW,
    objects: dict[str, Any] | None = None,
    deprecated: frozenset[str] = frozenset(),
) -> tuple[str, str]:
    with pytest.raises(DefinitionError) as error:
        validate_trigger(
            definition,
            object_types=objects or OBJECTS,
            link_types=LINKS,
            deprecated=deprecated,
            action=action,
        )
    return error.value.path, error.value.message


def test_a_valid_trigger_round_trips() -> None:
    definition = trigger()
    validate_trigger(
        definition, object_types=OBJECTS, link_types=LINKS, deprecated=frozenset(), action=REVIEW
    )
    assert TriggerDefinition.model_validate_json(definition.model_dump_json()) == definition


def test_unknown_fields_and_schedules_are_refused() -> None:
    with pytest.raises(ValidationError):
        trigger(schedule="daily")
    with pytest.raises(ValidationError):
        trigger(condition={"kind": "leaves_set"})


@pytest.mark.parametrize(
    ("update", "expected"),
    [
        (
            {"watch": {"kind": "around", "of": {"kind": "base", "types": ["shipment"]}}},
            ("watch", "Triggers watch a base object set"),
        ),
        (
            {"watch": {"kind": "base", "types": ["shipment", "person"]}},
            ("watch.types", "Watch exactly one object type"),
        ),
        (
            {"watch": {"kind": "base", "types": ["vessel"]}},
            ("watch.types.0", "Unknown object type"),
        ),
        (
            {
                "watch": {
                    "kind": "base",
                    "types": ["shipment"],
                    "filters": [{"property": "weight", "op": "missing"}],
                }
            },
            ("watch.filters.0.property", "shipment has no property weight"),
        ),
        (
            {"condition": {"kind": "property_changed", "properties": ["weight"]}},
            ("condition.properties.0", "shipment has no current property weight"),
        ),
        (
            {"condition": {"kind": "link_created", "link_type": "employed"}},
            ("condition.link_type", "This link type does not connect to shipment"),
        ),
        (
            {"condition": {"kind": "link_created", "link_type": "owns"}},
            ("condition.link_type", "Unknown link type"),
        ),
    ],
)
def test_definitions_are_checked_against_the_types(
    update: dict[str, Any], expected: tuple[str, str]
) -> None:
    assert refusal(trigger(**update)) == expected


def test_deprecated_types_and_retired_properties_are_refused() -> None:
    assert refusal(trigger(), deprecated=frozenset({"shipment"})) == (
        "watch.types.0",
        "This type is deprecated",
    )
    retired = trigger(
        watch={
            "kind": "base",
            "types": ["shipment"],
            "filters": [{"property": "received_crates", "op": "range", "gte": 1}],
        }
    )
    assert refusal(retired, objects={**OBJECTS, "shipment": RETIRED}) == (
        "watch.filters.0.property",
        "This property is retired",
    )


def effect(action: str, **parameters: str) -> dict[str, Any]:
    return {"effect": {"action": action, "title": "Task", "parameters": parameters}}


LINK_CONDITION = {"condition": {"kind": "link_created", "link_type": "ships"}}


@pytest.mark.parametrize(
    ("update", "action", "expected"),
    [
        ({}, None, ("effect.action", "Choose an active action type")),
        (
            effect("select_property_value"),
            BUILTINS["select_property_value"],
            ("effect.action", "This action cannot be proposed by a trigger"),
        ),
        (
            effect("review_shipment"),
            REVIEW,
            ("effect.parameters.shipment", "This parameter needs a value"),
        ),
        (
            effect("review_shipment", shipment="$link"),
            REVIEW,
            ("effect.parameters.shipment", "The link is available only to link triggers"),
        ),
        (
            effect("review_shipment", shipment="S1"),
            REVIEW,
            ("effect.parameters.shipment", "Bind the object or the link to this parameter"),
        ),
        (
            effect("review_shipment", shipment="$object", extra="x"),
            REVIEW,
            ("effect.parameters.extra", "Review shipment has no parameter extra"),
        ),
        (
            LINK_CONDITION | effect("retire_shipping", link="$link"),
            RETIRE,
            ("effect.cite_source", "This action needs evidence; cite the change's source"),
        ),
    ],
)
def test_effects_must_fit_their_action(
    update: dict[str, Any], action: ActionTypeDefinition | None, expected: tuple[str, str]
) -> None:
    assert refusal(trigger(**update), action=action) == expected


def test_link_triggers_bind_the_link_and_cite_its_source() -> None:
    definition = trigger(
        condition={"kind": "link_created", "link_type": "ships"},
        effect={
            "action": "retire_shipping",
            "title": "Check the new shipping link",
            "parameters": {"link": "$link"},
            "cite_source": True,
        },
    )
    validate_trigger(
        definition, object_types=OBJECTS, link_types=LINKS, deprecated=frozenset(), action=RETIRE
    )
