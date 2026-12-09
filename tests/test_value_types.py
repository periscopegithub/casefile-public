import time

import pytest

from harbor.action_contracts import DefinitionError
from harbor.ontology import OntologyError, validate_object
from harbor.ontology_contracts import (
    ObjectRecord,
    ObjectType,
    PropertyDefinition,
    TypeRef,
    ValueType,
)
from harbor.type_changes import check_value, describe_violation, validate_value_type

INCOTERM = ValueType(id="incoterm", label="Incoterm", base="text", enum_values=["FOB", "CIF"])
CRATES = ValueType(id="crate_count", label="Crate count", base="integer", minimum=0, maximum=100)
CODE = ValueType(id="code", label="Code", base="text", pattern="^[A-Z]{2}[0-9]+$")
SHORT = ValueType(id="short", label="Short", base="text", min_length=2, max_length=4)
DAY = ValueType(id="day", label="Day", base="date", minimum="2024-01-01", maximum="2024-12-31")
VALUE_TYPES = {(v.id, v.version): v for v in [INCOTERM, CRATES, CODE, SHORT, DAY]}


def typed(value_type: ValueType, kind: str, nullable: bool = False) -> PropertyDefinition:
    return PropertyDefinition(
        name="p",
        label="P",
        kind=kind,
        nullable=nullable,
        value_type=TypeRef(id=value_type.id, version=value_type.version),
    )


@pytest.mark.parametrize(
    ("value_type", "kind", "good", "bad", "rule"),
    [
        (INCOTERM, "text", "FOB", "EXW", "enum"),
        (CRATES, "integer", 100, 140, "range"),
        (CRATES, "integer", 0, -1, "range"),
        (CODE, "text", "HK123", "hk123", "pattern"),
        (SHORT, "text", "abcd", "abcde", "length"),
        (SHORT, "text", "ab", "a", "length"),
        (DAY, "date", "2024-06-30", "2025-01-01", "range"),
        (DAY, "date", "2024-01-01", "2023-12-31", "range"),
    ],
)
def test_check_value_accepts_and_refuses(
    value_type: ValueType, kind: str, good: object, bad: object, rule: str
) -> None:
    definition = typed(value_type, kind)
    assert check_value(definition, good, VALUE_TYPES) == []
    assert check_value(definition, bad, VALUE_TYPES) == [rule]


def test_kind_and_null_rules() -> None:
    assert check_value(typed(CRATES, "integer"), "many", VALUE_TYPES) == ["kind"]
    assert check_value(typed(CRATES, "integer"), None, VALUE_TYPES) == ["kind"]
    assert check_value(typed(CRATES, "integer", nullable=True), None, VALUE_TYPES) == []
    plain = PropertyDefinition(name="p", label="P", kind="integer")
    assert check_value(plain, 140, {}) == []


def test_violation_messages_are_plain() -> None:
    assert describe_violation("range", 140, CRATES) == "140 is outside 0–100 (Crate count)"
    assert describe_violation("enum", "EXW", INCOTERM) == "EXW is not one of FOB, CIF (Incoterm)"


def test_long_value_is_refused_by_the_cap_quickly() -> None:
    started = time.perf_counter()
    assert check_value(typed(CODE, "text"), "A" * 10_000, VALUE_TYPES) == ["pattern"]
    assert time.perf_counter() - started < 0.05


@pytest.mark.parametrize(
    ("facets", "path"),
    [
        ({"pattern": "(a+)+$"}, "pattern"),
        ({"pattern": "(?=a)b"}, "pattern"),
        ({"pattern": "(?<!a)b"}, "pattern"),
        ({"pattern": r"(a)\1"}, "pattern"),
        ({"pattern": "(?P<x>a)(?P=x)"}, "pattern"),
        ({"pattern": "("}, "pattern"),
        ({"pattern": "a" * 201}, "pattern"),
        ({"enum_values": []}, "enum_values"),
        ({"enum_values": ["A", "A"]}, "enum_values"),
        ({"enum_values": [""]}, "enum_values"),
        ({"enum_values": ["x" * 121]}, "enum_values"),
        ({"min_length": 5, "max_length": 2}, "max_length"),
    ],
)
def test_validate_value_type_refuses_unsafe_or_inconsistent_facets(facets: dict, path: str) -> None:
    started = time.perf_counter()
    with pytest.raises(DefinitionError) as error:
        validate_value_type(
            ValueType.model_validate({"id": "check", "label": "C", "base": "text", **facets})
        )
    assert error.value.path == path
    assert time.perf_counter() - started < 1


def test_range_bounds_must_be_ordered() -> None:
    with pytest.raises(DefinitionError) as error:
        validate_value_type(ValueType(id="bad", label="B", base="integer", minimum=5, maximum=1))
    assert error.value.path == "maximum"
    validate_value_type(CRATES)
    validate_value_type(DAY)
    validate_value_type(INCOTERM)


def test_write_validation_refuses_non_conforming_values() -> None:
    shipment = ObjectType(
        id="shipment",
        label="Shipment",
        properties=[
            PropertyDefinition(
                name="received_crates",
                label="Received",
                kind="integer",
                value_type=TypeRef(id="crate_count", version=1),
            )
        ],
    )
    record = ObjectRecord(
        id="S1", type_id="shipment", name="S1", properties={"received_crates": 140}
    )
    with pytest.raises(OntologyError, match="received_crates: 140 is outside 0–100"):
        validate_object(record, {("shipment", 1): shipment}, {}, VALUE_TYPES)
    validate_object(record, {("shipment", 1): shipment}, {})
    ok = record.model_copy(update={"properties": {"received_crates": 90}})
    validate_object(ok, {("shipment", 1): shipment}, {}, VALUE_TYPES)


@pytest.mark.parametrize(
    "pattern",
    [
        "(a|aa)+",
        r"\w*\w*\w*!",
        "a?a?a?aaa",
        "(ab|a){2,}c",
        r"[a-z]+\d*x?",
        "(a|a){40}",
        "(a|aa){30}",
        "(a+){20}",
        "((ab|cd)e){10}",
        "(a|a)" * 40,
        "(a|ab)" * 30,
        "(ab|cd)(ef|gh)x*",
        "a|b|c+d*",
        "(?x)#[\n(a|aa)+]",
        "(?x)#[\n" + "(a|a)" * 38 + "]",
    ],
)
def test_patterns_that_can_backtrack_widely_are_refused(pattern: str) -> None:
    with pytest.raises(DefinitionError) as error:
        validate_value_type(ValueType(id="risky", label="R", base="text", pattern=pattern))
    assert error.value.path == "pattern"


@pytest.mark.parametrize(
    "pattern",
    [
        "^[A-Z]{2}[0-9]+$",
        "^[A-Z]{3}$",
        "(ab){2}c?",
        r"[A-Z]{2}\d{4,6}",
        r"\(\*\)+",
        "^(GB|US|HK|FR)$",
        "(FOB|CIF)-[0-9]+",
    ],
)
def test_safe_patterns_are_accepted_and_bounded(pattern: str) -> None:
    value_type = ValueType(id="safe", label="S", base="text", pattern=pattern)
    validate_value_type(value_type)
    definition = PropertyDefinition(
        name="p", label="P", kind="text", value_type=TypeRef(id="safe", version=1)
    )
    started = time.perf_counter()
    for hostile in ("A" * 499 + "!", "ab" * 249 + "!", "(*)" * 166 + "!"):
        check_value(definition, hostile, {("safe", 1): value_type})
    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize(
    ("base", "facets", "path"),
    [
        ("timestamp", {"minimum": "2024-01-01T00:00:00"}, "minimum"),
        ("timestamp", {"maximum": "not a time"}, "maximum"),
        ("date", {"minimum": "2024-13-01"}, "minimum"),
        ("integer", {"maximum": 1.5}, "maximum"),
    ],
)
def test_bounds_must_be_values_of_the_base_kind(base: str, facets: dict, path: str) -> None:
    with pytest.raises(DefinitionError) as error:
        validate_value_type(
            ValueType.model_validate({"id": "bounded", "label": "B", "base": base, **facets})
        )
    assert error.value.path == path
    validate_value_type(
        ValueType(id="ok", label="O", base="timestamp", minimum="2024-01-01T00:00:00+00:00")
    )
