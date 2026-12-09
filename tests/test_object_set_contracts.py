from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from harbor.action_contracts import DefinitionError
from harbor.object_set_contracts import ObjectQuery, ObjectSet, validate_object_set
from harbor.ontology_contracts import EndpointPair, LinkType, ObjectType, PropertyDefinition

SETS: TypeAdapter[Any] = TypeAdapter(ObjectSet)


def prop(name: str, kind: str) -> PropertyDefinition:
    return PropertyDefinition.model_validate({"name": name, "label": name.title(), "kind": kind})


PERSON = ObjectType(
    id="person",
    label="Person",
    properties=[
        prop("age", "integer"),
        prop("score", "number"),
        prop("joined", "date"),
        prop("seen", "timestamp"),
        prop("active", "boolean"),
        prop("extra", "json"),
        prop("nickname", "text"),
        prop("code", "text"),
    ],
)
ORGANIZATION = ObjectType(
    id="organization", label="Organization", properties=[prop("code", "integer")]
)
# A legacy type that still declares a name property, which is inert: the name is not a property
SHIPMENT = ObjectType(id="shipment", label="Shipment", properties=[prop("name", "text")])
TYPES = {(PERSON.id, 1): PERSON, (ORGANIZATION.id, 1): ORGANIZATION, (SHIPMENT.id, 1): SHIPMENT}
LINKS = {
    "employed": LinkType(
        id="employed",
        label="Employed by",
        allowed_pairs=[EndpointPair(source="person", target="organization")],
    )
}


def base(**fields: Any) -> dict[str, Any]:
    return {"kind": "base", **fields}


def check(raw: dict[str, Any]) -> None:
    validate_object_set(SETS.validate_python(raw), TYPES, LINKS)


def test_nested_set_parses_and_validates() -> None:
    raw = {
        "kind": "intersect",
        "sets": [
            base(types=["person"], filters=[{"property": "age", "op": "range", "gte": 30}]),
            {
                "kind": "around",
                "of": base(types=["organization"], q="North"),
                "link_type": "employed",
                "direction": "in",
            },
        ],
    }
    check(raw)
    query = ObjectQuery.model_validate({"set": raw})
    assert query.limit == 25
    assert query.cursor is None


def nest(depth: int) -> dict[str, Any]:
    raw = base()
    for _ in range(depth):
        raw = {"kind": "union", "sets": [raw, base()]}
    return raw


def around(chain: int) -> dict[str, Any]:
    raw = base()
    for _ in range(chain):
        raw = {"kind": "around", "of": raw}
    return raw


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (nest(4), "nesting depth"),
        (around(4), "Search Around"),
        ({"kind": "union", "sets": [base()] * 6}, "at most 5"),
        ({"kind": "union", "sets": [base()]}, "at least 2"),
        (base(filters=[{"property": "age", "op": "missing"}] * 11), "at most 10"),
        (base(filters=[{"property": "code", "op": "in", "values": list(range(51))}]), "at most 50"),
        (base(linked_to=[{"link_type": "employed", "object_id": "O1"}] * 4), "at most 3"),
        (base(filters=[{"property": "age", "op": "equals"}]), "needs a value"),
        (base(filters=[{"property": "age", "op": "in", "values": []}]), "one or more values"),
        (base(filters=[{"property": "age", "op": "range"}]), "gte or lte"),
        (base(filters=[{"property": "age", "op": "missing", "value": 1}]), "takes no operand"),
        (base(filters=[{"property": "age", "op": "not_equals", "value": 1}]), "op"),
        (base(unknown=True), "Extra inputs"),
        ({"kind": "not", "sets": []}, "kind"),
    ],
)
def test_limits_and_shapes_are_rejected(raw: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        SETS.validate_python(raw)


def test_depth_3_and_chain_3_are_allowed() -> None:
    check(nest(3))
    check(around(3))


@pytest.mark.parametrize(
    ("raw", "path", "message"),
    [
        (base(types=["ship"]), "set.types.0", "Unknown object type ship"),
        (
            base(filters=[{"property": "height", "op": "missing"}]),
            "set.filters.0.property",
            "Unknown property height",
        ),
        (
            base(filters=[{"property": "x'); DROP TABLE ontology_objects;--", "op": "missing"}]),
            "set.filters.0.property",
            "Unknown property",
        ),
        (
            base(filters=[{"property": "code", "op": "missing"}]),
            "set.filters.0.property",
            "different kinds",
        ),
        (
            base(types=["person"], filters=[{"property": "name", "op": "equals", "value": "Ada"}]),
            "set.filters.0.property",
            "The object's name is not a property; search it with q",
        ),
        (
            base(types=["shipment"], filters=[{"property": "name", "op": "missing"}]),
            "set.filters.0.property",
            "The object's name is not a property; search it with q",
        ),
        (
            base(types=["person"], filters=[{"property": "age", "op": "equals", "value": "x"}]),
            "set.filters.0.value",
            "Expected integer",
        ),
        (
            base(types=["person"], filters=[{"property": "age", "op": "range", "gte": "x"}]),
            "set.filters.0.gte",
            "Expected number",
        ),
        (
            base(
                types=["person"],
                filters=[{"property": "joined", "op": "range", "lte": "2024-13-01"}],
            ),
            "set.filters.0.lte",
            "Expected date",
        ),
        (
            base(
                types=["person"],
                filters=[{"property": "seen", "op": "range", "gte": "2024-01-01T00:00"}],
            ),
            "set.filters.0.gte",
            "Expected timestamp",
        ),
        (
            base(types=["person"], filters=[{"property": "active", "op": "range", "gte": 1}]),
            "set.filters.0.op",
            "boolean supports",
        ),
        (
            base(types=["person"], filters=[{"property": "extra", "op": "equals", "value": "x"}]),
            "set.filters.0.op",
            "json supports",
        ),
        (
            base(
                types=["person"], filters=[{"property": "nickname", "op": "in", "values": ["a", 2]}]
            ),
            "set.filters.0.values.1",
            "Expected text",
        ),
        (
            base(linked_to=[{"link_type": "owns", "object_id": "O1"}]),
            "set.linked_to.0.link_type",
            "Unknown link type owns",
        ),
        (
            {"kind": "around", "of": base(), "link_type": "owns"},
            "set.link_type",
            "Unknown link type owns",
        ),
        ({"kind": "around", "of": base(types=["ship"])}, "set.of.types.0", "Unknown object type"),
        (
            {"kind": "subtract", "sets": [base(), base(types=["ship"])]},
            "set.sets.1.types.0",
            "Unknown object type",
        ),
    ],
)
def test_definition_errors_name_their_path(raw: dict[str, Any], path: str, message: str) -> None:
    with pytest.raises(DefinitionError) as error:
        check(raw)
    assert error.value.path == path
    assert message in error.value.message


def test_typed_filters_accept_their_kinds() -> None:
    check(
        base(
            types=["person"],
            filters=[
                {"property": "age", "op": "in", "values": [30, 31]},
                {"property": "score", "op": "range", "gte": 1, "lte": 2.5},
                {"property": "joined", "op": "range", "gte": "2024-01-01"},
                {"property": "seen", "op": "range", "lte": "2024-01-01T00:00:00+08:00"},
                {"property": "active", "op": "equals", "value": True},
                {"property": "extra", "op": "missing"},
                {"property": "nickname", "op": "range", "gte": "a", "lte": "m"},
            ],
        )
    )
    check(base(types=["person"], filters=[{"property": "code", "op": "equals", "value": "A1"}]))


def test_query_bounds() -> None:
    with pytest.raises(ValidationError):
        ObjectQuery.model_validate({"set": base(), "limit": 101})
    with pytest.raises(ValidationError):
        ObjectQuery.model_validate({"set": base(), "cursor": "x" * 3001})
