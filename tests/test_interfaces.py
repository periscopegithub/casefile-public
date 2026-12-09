from harbor.ontology_contracts import Interface, ObjectType, PropertyDefinition, TypeRef, ValueType
from harbor.type_changes import conforms

COUNTRY = ValueType(id="country_code", label="Country", base="text", enum_values=["GB", "US", "HK"])
WIDE = COUNTRY.model_copy(update={"version": 2, "enum_values": ["GB", "US", "HK", "FR"]})
VALUE_TYPES = {(v.id, v.version): v for v in [COUNTRY, WIDE]}
PARTY = Interface(
    id="party",
    label="Party",
    properties=[
        PropertyDefinition(
            name="country",
            label="Country",
            kind="text",
            nullable=True,
            value_type=TypeRef(id="country_code", version=2),
        ),
    ],
)


def person(**update: object) -> ObjectType:
    country = PropertyDefinition(
        name="country",
        label="Country",
        kind="text",
        nullable=True,
        value_type=TypeRef(id="country_code", version=2),
    )
    return ObjectType(id="person", label="Person", properties=[country.model_copy(update=update)])


def test_conforming_type_passes() -> None:
    assert conforms(person(), PARTY, VALUE_TYPES) == []
    tighter = person(value_type=TypeRef(id="country_code", version=1))
    assert conforms(tighter, PARTY, VALUE_TYPES) == []
    required = person(nullable=False)
    assert conforms(required, PARTY, VALUE_TYPES) == []


def test_missing_and_deprecated_properties_fail() -> None:
    empty = ObjectType(id="org", label="Org", properties=[])
    assert [r.rule for r in conforms(empty, PARTY, VALUE_TYPES)] == ["missing"]
    assert [r.rule for r in conforms(person(deprecated=True), PARTY, VALUE_TYPES)] == ["missing"]


def test_kind_nullability_and_looser_value_type_fail() -> None:
    assert [r.rule for r in conforms(person(kind="json"), PARTY, VALUE_TYPES)] == ["kind"]
    strict = PARTY.model_copy(
        update={"properties": [PARTY.properties[0].model_copy(update={"nullable": False})]}
    )
    assert [r.rule for r in conforms(person(), strict, VALUE_TYPES)] == ["nullable"]
    narrow = PARTY.model_copy(
        update={
            "properties": [
                PARTY.properties[0].model_copy(
                    update={"value_type": TypeRef(id="country_code", version=1)}
                )
            ]
        }
    )
    assert [r.rule for r in conforms(person(), narrow, VALUE_TYPES)] == ["value_type"]
    assert [r.rule for r in conforms(person(value_type=None), PARTY, VALUE_TYPES)] == ["value_type"]
