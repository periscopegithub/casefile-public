import re
import re._constants as _constants  # noqa: PLC2701
import re._parser as _parser  # noqa: PLC2701
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, Literal

from harbor.action_contracts import DefinitionError
from harbor.ontology import OntologyError, validate_value
from harbor.ontology_contracts import (
    CARDINALITY_LIMITS,
    ChangeKind,
    ChangeReason,
    Classification,
    EndpointPair,
    Interface,
    LinkType,
    ObjectType,
    PropertyDefinition,
    PropertyValue,
    TypeRef,
    ValueType,
)

Rule = Literal["kind", "enum", "pattern", "range", "length"]
ValueTypes = Mapping[tuple[str, int], ValueType]
Interfaces = Mapping[tuple[str, int], Interface]
TypeDefinition = ObjectType | LinkType
STRENGTH: dict[ChangeKind, int] = {"compatible": 0, "constraining": 1, "refused": 2}
PATTERN_LIMIT = 200
VALUE_LIMIT = 500
UNSAFE = ("(?=", "(?!", "(?<=", "(?<!", "(?P=")
BACKREFERENCE = re.compile(r"\\[1-9]")
MAX_REPEATS = 2
BOUNDED = re.compile(r"\{(\d*)(,?)(\d*)\}")


def number(value: float | str) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


def validate_value_type(value_type: ValueType) -> None:
    pattern = value_type.pattern
    if pattern is not None:
        if len(pattern) > PATTERN_LIMIT:
            raise DefinitionError("pattern", f"Patterns are limited to {PATTERN_LIMIT} characters")
        if any(token in pattern for token in UNSAFE) or BACKREFERENCE.search(pattern):
            raise DefinitionError("pattern", "Lookarounds and backreferences are not allowed")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise DefinitionError("pattern", f"Invalid pattern: {exc}") from exc
        repeats, repeated_group = variable_repeats(pattern)
        if repeated_group:
            raise DefinitionError(
                "pattern",
                "Repeat only single characters or classes, without alternatives, lookarounds "
                "or back-references",
            )
        if repeats > MAX_REPEATS:
            raise DefinitionError(
                "pattern",
                f"Use at most {MAX_REPEATS} choices: parts that vary in length (*, +, ?, {{n,m}}) "
                "or groups of alternatives",
            )
    if value_type.enum_values is not None:
        values = value_type.enum_values
        if not 1 <= len(values) <= 200:
            raise DefinitionError("enum_values", "List between 1 and 200 values")
        if len(set(values)) != len(values):
            raise DefinitionError("enum_values", "Values must be distinct")
        if any(not v.strip() or len(v) > 120 for v in values):
            raise DefinitionError("enum_values", "Values must be 1 to 120 characters")
    low, high = value_type.minimum, value_type.maximum
    for facet, bound in (("minimum", low), ("maximum", high)):
        if bound is not None and not valid_bound(value_type.base, bound):
            raise DefinitionError(facet, f"Must be a valid {value_type.base} value")
    low, high = value_type.minimum, value_type.maximum
    if low is not None and high is not None and less(value_type, high, low):
        raise DefinitionError("maximum", "Maximum must not be below minimum")
    if (
        value_type.min_length is not None
        and value_type.max_length is not None
        and value_type.max_length < value_type.min_length
    ):
        raise DefinitionError("max_length", "Maximum length must not be below minimum length")


def valid_bound(base: str, bound: float | str) -> bool:
    if base in {"date", "timestamp"}:
        try:
            validate_value("date" if base == "date" else "timestamp", bound)
        except OntologyError:
            return False
        return True
    if not isinstance(bound, int | float) or isinstance(bound, bool):
        return False
    return base != "integer" or float(bound).is_integer()


REPEATS = {
    getattr(_constants, name)
    for name in ("MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT")
    if hasattr(_constants, name)
}
BRANCH = getattr(_constants, "BRANCH")  # noqa: B009
SUBPATTERN = getattr(_constants, "SUBPATTERN")  # noqa: B009
REFUSED = {
    getattr(_constants, name)
    for name in ("ASSERT", "ASSERT_NOT", "GROUPREF", "GROUPREF_EXISTS", "ATOMIC_GROUP")
    if hasattr(_constants, name)
}


def choices(items: Iterable[tuple[object, Any]]) -> tuple[int, bool]:
    count, refused = 0, False
    for op, value in items:
        if op in REFUSED:
            refused = True
        elif op in REPEATS:
            low, high, inner = value
            nested, deeper = choices(inner)
            varies = low != high
            grouped = any(child == SUBPATTERN for child, _ in inner)
            refused = refused or deeper or nested > 0 or (varies and grouped)
            count += nested + varies
        elif op == BRANCH:
            count += 1
            for branch in value[1]:
                nested, deeper = choices(branch)
                count, refused = count + nested, refused or deeper
        elif op == SUBPATTERN:
            nested, deeper = choices(value[-1])
            count, refused = count + nested, refused or deeper
    return count, refused


def variable_repeats(pattern: str) -> tuple[int, bool]:
    """Count choice points (repeats that vary in length and sets of alternatives) on Python's
    own parse of the pattern, and whether a repeat covers a choice point or a group, or the
    pattern looks around or refers back: together they bound how far matching backtracks."""
    return choices(_parser.parse(pattern).data)


def less(value_type: ValueType, left: object, right: object) -> bool:
    if value_type.base in {"date", "timestamp"}:
        if not isinstance(left, str) or not isinstance(right, str):
            return False
        if value_type.base == "timestamp":
            return datetime.fromisoformat(left) < datetime.fromisoformat(right)
        return left < right
    if isinstance(left, int | float) and isinstance(right, int | float):
        return float(left) < float(right)
    return False


def resolve(reference: TypeRef | None, value_types: ValueTypes) -> ValueType | None:
    if reference is None:
        return None
    found = value_types.get((reference.id, reference.version))
    if found is None:
        raise OntologyError(f"Unknown value type {reference.id} v{reference.version}")
    return found


def check_value(
    definition: PropertyDefinition, value: PropertyValue, value_types: ValueTypes
) -> list[Rule]:
    if value is None:
        return [] if definition.nullable else ["kind"]
    try:
        validate_value(definition.kind, value)
    except OntologyError:
        return ["kind"]
    value_type = resolve(definition.value_type, value_types)
    if value_type is None:
        return []
    broken: list[Rule] = []
    if value_type.enum_values is not None and value not in value_type.enum_values:
        broken.append("enum")
    if value_type.pattern is not None and (
        not isinstance(value, str)
        or len(value) > VALUE_LIMIT
        or re.fullmatch(value_type.pattern, value) is None
    ):
        broken.append("pattern")
    if isinstance(value, str) and (
        (value_type.min_length is not None and len(value) < value_type.min_length)
        or (value_type.max_length is not None and len(value) > value_type.max_length)
    ):
        broken.append("length")
    if (value_type.minimum is not None and less(value_type, value, value_type.minimum)) or (
        value_type.maximum is not None and less(value_type, value_type.maximum, value)
    ):
        broken.append("range")
    return broken


def describe_violation(rule: str, value: PropertyValue, value_type: ValueType | None) -> str:
    label = f" ({value_type.label})" if value_type else ""
    shown = (
        value
        if isinstance(value, str)
        else number(value)
        if isinstance(value, int | float)
        else repr(value)
    )
    if value_type is None or rule == "kind":
        return "Missing a required value" if value is None else f"{shown} is not a valid value"
    if rule == "enum":
        return f"{shown} is not one of {', '.join(value_type.enum_values or [])}{label}"
    if rule == "pattern":
        return f"{shown} does not match the required pattern{label}"
    if rule == "length":
        return f"{shown} has the wrong length{label}"
    low, high = value_type.minimum, value_type.maximum
    if low is not None and high is not None:
        return f"{shown} is outside {number(low)}–{number(high)}{label}"
    if low is not None:
        return f"{shown} is below {number(low)}{label}"
    return f"{shown} is above {number(high or 0)}{label}"


def check_property(
    definition: PropertyDefinition, value: PropertyValue, value_types: ValueTypes
) -> None:
    broken = check_value(definition, value, value_types)
    if not broken:
        return
    if broken == ["kind"] and value is not None:
        raise OntologyError(f"Property requires {definition.kind}")
    message = describe_violation(broken[0], value, resolve(definition.value_type, value_types))
    raise OntologyError(f"{definition.name}: {message}")


def looser_or_equal(before: ValueType, after: ValueType) -> bool:
    if before.base != after.base:
        return False
    if before.enum_values is not None and (
        after.enum_values is not None and not set(before.enum_values) <= set(after.enum_values)
    ):
        return False
    if before.enum_values is None and after.enum_values is not None:
        return False
    if after.pattern is not None and after.pattern != before.pattern:
        return False

    def wider(old: object, new: object, lower: bool) -> bool:
        if new is None:
            return True
        if old is None:
            return False
        return not (less(after, old, new) if lower else less(after, new, old))

    def longer(old: int | None, new: int | None, lower: bool) -> bool:
        if new is None:
            return True
        return old is not None and (new <= old if lower else new >= old)

    return (
        wider(before.minimum, after.minimum, True)
        and wider(before.maximum, after.maximum, False)
        and longer(before.min_length, after.min_length, True)
        and longer(before.max_length, after.max_length, False)
    )


def conforms(
    object_type: ObjectType, interface: Interface, value_types: ValueTypes
) -> list[ChangeReason]:
    reasons: list[ChangeReason] = []
    own = {p.name: p for p in object_type.properties if not p.deprecated}
    for wanted in interface.properties:
        found = own.get(wanted.name)
        name = f"{interface.label} needs {wanted.name}"
        if found is None:
            reasons.append(refuse("implements", "missing", f"{name} ({wanted.kind})"))
        elif found.kind != wanted.kind:
            reasons.append(refuse("implements", "kind", f"{name} as {wanted.kind}"))
        elif not wanted.nullable and found.nullable:
            reasons.append(refuse("implements", "nullable", f"{name} to be required"))
        elif wanted.value_type is not None:
            required = value_types.get((wanted.value_type.id, wanted.value_type.version))
            given = (
                value_types.get((found.value_type.id, found.value_type.version))
                if found.value_type
                else None
            )
            if (
                required is None
                or given is None
                or given.id != required.id
                or not looser_or_equal(given, required)
            ):
                reasons.append(
                    refuse("implements", "value_type", f"{name} limited by {wanted.value_type.id}")
                )
    return reasons


def refuse(path: str, rule: str, message: str) -> ChangeReason:
    return ChangeReason(path=path, rule=rule, message=message, kind="refused")


def reason(path: str, rule: str, message: str, kind: ChangeKind) -> ChangeReason:
    return ChangeReason(path=path, rule=rule, message=message, kind=kind)


def property_reasons(
    before: Sequence[PropertyDefinition],
    after: Sequence[PropertyDefinition],
    value_types: ValueTypes,
) -> list[ChangeReason]:
    reasons: list[ChangeReason] = []
    previous = {p.name: p for p in before}
    if len({p.name for p in after}) != len(after):
        reasons.append(refuse("properties", "duplicate", "Property names must be distinct"))
    names = {p.name for p in after}
    for gone in previous.keys() - names:
        reasons.append(refuse("properties", "removed", f"Retire {gone} instead of removing it"))
    for index, prop in enumerate(after):
        path = f"properties.{index}"
        value_type = None
        if prop.value_type is not None:
            value_type = value_types.get((prop.value_type.id, prop.value_type.version))
            if value_type is None:
                reasons.append(refuse(f"{path}.value_type", "reference", "Unknown value type"))
            elif value_type.base != prop.kind:
                reasons.append(
                    refuse(
                        f"{path}.value_type",
                        "base",
                        f"{value_type.label} holds {value_type.base}, not {prop.kind}",
                    )
                )
        old = previous.get(prop.name)
        if old is None:
            reasons.append(reason(path, "added", f"Adds {prop.name}", "compatible"))
            continue
        if old.kind != prop.kind:
            reasons.append(
                refuse(
                    f"{path}.kind",
                    "kind",
                    f"{prop.name} cannot change from {old.kind} to {prop.kind}",
                )
            )
        if old.label != prop.label:
            reasons.append(reason(f"{path}.label", "label", f"Relabels {prop.name}", "compatible"))
        if old.description != prop.description:
            reasons.append(
                reason(f"{path}.description", "label", f"Describes {prop.name}", "compatible")
            )
        if old.deprecated != prop.deprecated:
            verb = "Retires" if prop.deprecated else "Restores"
            reasons.append(
                reason(f"{path}.deprecated", "deprecated", f"{verb} {prop.name}", "compatible")
            )
        if old.nullable and not prop.nullable:
            reasons.append(
                reason(
                    f"{path}.nullable", "nullable", f"{prop.name} must have a value", "constraining"
                )
            )
        elif prop.nullable and not old.nullable:
            reasons.append(
                reason(f"{path}.nullable", "nullable", f"{prop.name} may be empty", "compatible")
            )
        if old.value_type != prop.value_type:
            reasons.append(
                value_type_reason(f"{path}.value_type", prop.name, old, value_type, value_types)
            )
    return reasons


def value_type_reason(
    path: str,
    name: str,
    old: PropertyDefinition,
    new: ValueType | None,
    value_types: ValueTypes,
) -> ChangeReason:
    if new is None:
        return reason(path, "value_type", f"Lifts the limits on {name}", "compatible")
    previous = (
        value_types.get((old.value_type.id, old.value_type.version)) if old.value_type else None
    )
    if previous is not None and previous.id == new.id and looser_or_equal(previous, new):
        return reason(
            path, "value_type", f"Loosens {name} to {new.label} v{new.version}", "compatible"
        )
    return reason(
        path, "value_type", f"Limits {name} to {new.label} v{new.version}", "constraining"
    )


def classify(
    before: TypeDefinition | None,
    after: TypeDefinition,
    *,
    value_types: ValueTypes,
    interfaces: Interfaces,
) -> Classification:
    reasons: list[ChangeReason] = []
    if before is None:
        reasons.append(reason("", "new", f"New type {after.id}", "compatible"))
        reasons += [
            r for r in property_reasons([], after.properties, value_types) if r.kind != "compatible"
        ]
        if isinstance(after, ObjectType):
            reasons += implements_reasons([], after, value_types, interfaces)
        return summarize(reasons)
    if type(before) is not type(after):
        return summarize([refuse("", "kind", "An object type cannot become a link type")])
    if after.id != before.id:
        reasons.append(refuse("id", "identity", "Type ids never change"))
    if after.version != before.version + 1:
        reasons.append(refuse("version", "version", f"The next version is {before.version + 1}"))
    if after.label != before.label:
        reasons.append(reason("label", "label", "Relabels the type", "compatible"))
    if after.description != before.description:
        reasons.append(reason("description", "label", "Describes the type", "compatible"))
    reasons += property_reasons(before.properties, after.properties, value_types)
    if isinstance(before, ObjectType) and isinstance(after, ObjectType):
        reasons += implements_reasons(before.implements, after, value_types, interfaces)
    if isinstance(before, LinkType) and isinstance(after, LinkType):
        reasons += link_reasons(before, after)
    return summarize(reasons)


def implements_reasons(
    before: Sequence[TypeRef],
    after: ObjectType,
    value_types: ValueTypes,
    interfaces: Interfaces,
) -> list[ChangeReason]:
    reasons: list[ChangeReason] = []
    if len({r.id for r in after.implements}) != len(after.implements):
        reasons.append(refuse("implements", "duplicate", "Implement each interface once"))
    for index, ref in enumerate(after.implements):
        path = f"implements.{index}"
        interface = interfaces.get((ref.id, ref.version))
        if interface is None:
            reasons.append(refuse(path, "reference", f"Unknown interface {ref.id} v{ref.version}"))
            continue
        missing = conforms(after, interface, value_types)
        if missing:
            reasons += [r.model_copy(update={"path": path}) for r in missing]
        elif ref not in before:
            reasons.append(
                reason(path, "implements", f"Implements {interface.label}", "compatible")
            )
    for ref in before:
        if all(r.id != ref.id for r in after.implements):
            reasons.append(
                reason("implements", "implements", f"Stops implementing {ref.id}", "compatible")
            )
    return reasons


def link_reasons(before: LinkType, after: LinkType) -> list[ChangeReason]:
    reasons: list[ChangeReason] = []
    if before.directional != after.directional:
        reasons.append(refuse("directional", "directional", "Direction cannot change"))
    for side in ("source_label", "target_label"):
        if getattr(before, side) != getattr(after, side):
            reasons.append(reason(side, "label", "Renames a side", "compatible"))
    if before.cardinality != after.cardinality:
        tighter = (
            not CARDINALITY_LIMITS[after.cardinality] <= CARDINALITY_LIMITS[before.cardinality]
        )
        reasons.append(
            reason(
                "cardinality",
                "cardinality",
                f"Cardinality {before.cardinality} → {after.cardinality}",
                "constraining" if tighter else "compatible",
            )
        )
    kept: set[EndpointPair] = set(after.allowed_pairs)
    if any(pair not in kept for pair in before.allowed_pairs):
        reasons.append(reason("allowed_pairs", "pair", "Removes an allowed pair", "constraining"))
    for index, pair in enumerate(after.allowed_pairs):
        if pair not in before.allowed_pairs:
            reasons.append(
                reason(
                    f"allowed_pairs.{index}",
                    "pair",
                    f"Allows {pair.source} → {pair.target}",
                    "compatible",
                )
            )
    if before.metadata != after.metadata:
        reasons.append(reason("metadata", "label", "Changes link metadata", "compatible"))
    return reasons


def summarize(reasons: list[ChangeReason]) -> Classification:
    strongest: ChangeKind = "compatible"
    for item in reasons:
        if STRENGTH[item.kind] > STRENGTH[strongest]:
            strongest = item.kind
    return Classification(kind=strongest, reasons=reasons)
