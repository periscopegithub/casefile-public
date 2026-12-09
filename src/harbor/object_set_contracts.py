from collections.abc import Mapping
from typing import Annotated, Literal, Self, TypeAlias

from pydantic import Field, StrictBool, StrictFloat, StrictInt, StrictStr, model_validator

from harbor.action_contracts import DefinitionError
from harbor.ontology import OntologyError, validate_value
from harbor.ontology_contracts import (
    NAME_KEY,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologyContract,
    PropertyKind,
    TypeStatus,
    blank,
)

TypeId = Annotated[str, Field(min_length=1, max_length=80)]
Scalar: TypeAlias = StrictStr | StrictInt | StrictFloat | StrictBool
Bound: TypeAlias = StrictStr | StrictInt | StrictFloat
Direction = Literal["out", "in", "either"]
MAX_DEPTH = 3
MAX_AROUND = 3
OPERATORS: Mapping[PropertyKind, frozenset[str]] = {
    "text": frozenset({"equals", "in", "missing", "range"}),
    "integer": frozenset({"equals", "in", "missing", "range"}),
    "number": frozenset({"equals", "in", "missing", "range"}),
    "date": frozenset({"equals", "in", "missing", "range"}),
    "timestamp": frozenset({"equals", "in", "missing", "range"}),
    "boolean": frozenset({"equals", "missing"}),
    "json": frozenset({"missing"}),
}


class PropertyFilter(OntologyContract):
    property: Annotated[str, Field(min_length=1, max_length=80)]
    op: Literal["equals", "in", "missing", "range"]
    value: Scalar | None = None
    values: list[Scalar] = Field(default_factory=list, max_length=50)
    gte: Bound | None = None
    lte: Bound | None = None

    @model_validator(mode="after")
    def operands_fit(self) -> Self:
        given = {
            name
            for name, present in (
                ("value", self.value is not None),
                ("values", bool(self.values)),
                ("gte", self.gte is not None),
                ("lte", self.lte is not None),
            )
            if present
        }
        match self.op:
            case "equals" if given != {"value"}:
                raise ValueError("equals needs a value and nothing else")
            case "in" if given != {"values"}:
                raise ValueError("in needs one or more values and nothing else")
            case "range" if not given or not given <= {"gte", "lte"}:
                raise ValueError("range needs gte or lte and nothing else")
            case "missing" if given:
                raise ValueError("missing takes no operand")
            case _:
                return self


class LinkedTo(OntologyContract):
    link_type: TypeId
    object_id: Annotated[str, Field(min_length=1, max_length=80)]
    direction: Direction = "either"


class BaseSet(OntologyContract):
    kind: Literal["base"]
    types: list[TypeId] = Field(default_factory=list, max_length=20)
    q: str = Field(default="", max_length=200)
    filters: list[PropertyFilter] = Field(default_factory=list, max_length=10)
    linked_to: list[LinkedTo] = Field(default_factory=list, max_length=3)
    violations: bool = Field(default=False, exclude_if=blank)


class AroundSet(OntologyContract):
    kind: Literal["around"]
    of: "ObjectSet"
    link_type: TypeId | None = None
    direction: Direction = "either"
    types: list[TypeId] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def chain_fits(self) -> Self:
        if around_chain(self) > MAX_AROUND:
            raise ValueError(f"Search Around can chain at most {MAX_AROUND} hops")
        return self


class CombinedSet(OntologyContract):
    kind: Literal["union", "intersect", "subtract"]
    sets: list["ObjectSet"] = Field(min_length=2, max_length=5)

    @model_validator(mode="after")
    def depth_fits(self) -> Self:
        if depth(self) > MAX_DEPTH:
            raise ValueError(f"Sets allow a nesting depth of at most {MAX_DEPTH}")
        return self


ObjectSet: TypeAlias = Annotated[BaseSet | AroundSet | CombinedSet, Field(discriminator="kind")]
AroundSet.model_rebuild()
CombinedSet.model_rebuild()


def depth(node: BaseSet | AroundSet | CombinedSet) -> int:
    match node:
        case BaseSet():
            return 0
        case AroundSet():
            return depth(node.of)
        case CombinedSet():
            return 1 + max(depth(child) for child in node.sets)


def around_chain(node: BaseSet | AroundSet | CombinedSet) -> int:
    return 1 + around_chain(node.of) if isinstance(node, AroundSet) else 0


class ObjectQuery(OntologyContract):
    set: ObjectSet
    limit: int = Field(default=25, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=3000)


class ObjectQueryPage(OntologyContract):
    items: list[ObjectRecord]
    total: int
    counts: dict[str, int]
    next_cursor: str | None = None


SetName = Annotated[str, Field(min_length=1, max_length=100, pattern=r"\S")]


class SavedObjectSet(OntologyContract):
    id: str
    name: str
    version: int
    set: ObjectSet
    stale: bool = False
    stale_reason: str = ""


class SaveObjectSet(OntologyContract):
    name: SetName
    set: ObjectSet
    expected_version: int | None = Field(default=None, ge=1)


class SavedSetRun(OntologyContract):
    limit: int = Field(default=25, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=3000)


class BackupSavedObjectSet(OntologyContract):
    user_id: str
    id: str
    name: SetName
    version: int = Field(ge=1)
    set: ObjectSet


class QueryField(OntologyContract):
    name: str
    label: str
    kind: PropertyKind
    deprecated: bool = False


class QueryObjectType(OntologyContract):
    id: str
    label: str
    properties: list[QueryField]
    status: TypeStatus = "active"


class QueryLinkType(OntologyContract):
    id: str
    label: str
    directional: bool
    status: TypeStatus = "active"
    source_label: str = ""
    target_label: str = ""


class QueryFields(OntologyContract):
    object_types: list[QueryObjectType]
    link_types: list[QueryLinkType]


def validate_object_set(
    node: BaseSet | AroundSet | CombinedSet,
    object_types: Mapping[tuple[str, int], ObjectType],
    link_types: Mapping[str, LinkType],
    path: str = "set",
) -> None:
    """Check a set against the case's types; raise DefinitionError naming the field path.

    `object_types` holds every saved version; `link_types` maps each id to its latest version.
    """
    known = {type_id for type_id, _ in object_types}

    def check_types(types: list[str], at: str) -> None:
        for index, type_id in enumerate(types):
            if type_id not in known:
                raise DefinitionError(f"{at}.types.{index}", f"Unknown object type {type_id}")

    def check_link_type(link_type: str, at: str) -> None:
        if link_type not in link_types:
            raise DefinitionError(at, f"Unknown link type {link_type}")

    match node:
        case BaseSet():
            check_types(node.types, path)
            chosen = [
                t
                for (type_id, _), t in object_types.items()
                if not node.types or type_id in node.types
            ]
            for index, item in enumerate(node.filters):
                check_filter(item, chosen, f"{path}.filters.{index}")
            for index, link in enumerate(node.linked_to):
                check_link_type(link.link_type, f"{path}.linked_to.{index}.link_type")
        case AroundSet():
            validate_object_set(node.of, object_types, link_types, f"{path}.of")
            if node.link_type is not None:
                check_link_type(node.link_type, f"{path}.link_type")
            check_types(node.types, path)
        case CombinedSet():
            for index, child in enumerate(node.sets):
                validate_object_set(child, object_types, link_types, f"{path}.sets.{index}")


def property_kind(name: str, types: list[ObjectType], path: str) -> PropertyKind:
    kinds: set[PropertyKind] = {p.kind for t in types for p in t.properties if p.name == name}
    if not kinds:
        raise DefinitionError(f"{path}.property", f"Unknown property {name}")
    if len(kinds) > 1:
        raise DefinitionError(
            f"{path}.property", f"Property {name} has different kinds across types"
        )
    return kinds.pop()


def check_filter(item: PropertyFilter, types: list[ObjectType], path: str) -> None:
    if item.property == NAME_KEY:
        raise DefinitionError(
            f"{path}.property", "The object's name is not a property; search it with q"
        )
    kind = property_kind(item.property, types, path)
    if item.op not in OPERATORS[kind]:
        raise DefinitionError(f"{path}.op", f"{kind} supports {', '.join(sorted(OPERATORS[kind]))}")
    bound_kind: PropertyKind = "number" if kind == "integer" else kind
    operands: list[tuple[str, Scalar | None, PropertyKind]] = [
        ("value", item.value, kind),
        *((f"values.{i}", v, kind) for i, v in enumerate(item.values)),
        ("gte", item.gte, bound_kind),
        ("lte", item.lte, bound_kind),
    ]
    for name, value, expected in operands:
        if value is None:
            continue
        try:
            validate_value(expected, value)
        except OntologyError:
            raise DefinitionError(f"{path}.{name}", f"Expected {expected}") from None
