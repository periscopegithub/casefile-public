from datetime import date
from typing import Annotated, Final, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

PropertyValue = (
    StrictStr | StrictInt | StrictFloat | StrictBool | list[JsonValue] | dict[str, JsonValue] | None
)
PropertyKind = Literal["text", "integer", "number", "boolean", "date", "timestamp", "json"]
Cardinality = Literal["many_to_many", "one_to_many", "many_to_one", "one_to_one"]
TypeKind = Literal["object", "link", "value", "interface"]
TypeStatus = Literal["experimental", "active", "deprecated"]
TypeSlug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,59}$")]
# Which sides a link type limits: "source" means each target has at most one source.
CARDINALITY_LIMITS: dict[str, frozenset[str]] = {
    "many_to_many": frozenset(),
    "one_to_many": frozenset({"source"}),
    "many_to_one": frozenset({"target"}),
    "one_to_one": frozenset({"source", "target"}),
}
# The candidates of an object's name are stored under this key for every type; an object's
# properties never hold it.
NAME_KEY: Final = "name"


def blank(value: object) -> bool:
    return not value


def unset(value: object) -> bool:
    return value is None


class OntologyContract(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


# Fields added for schema evolution are left out of dumps while they hold their default, so
# payloads stored before them serialize, compare and hash exactly as they did.
class TypeRef(OntologyContract):
    id: TypeSlug
    version: int = Field(ge=1)


class PropertyDefinition(OntologyContract):
    name: str
    label: str
    kind: PropertyKind
    nullable: bool = False
    description: str = Field(default="", max_length=1000, exclude_if=blank)
    value_type: TypeRef | None = Field(default=None, exclude_if=unset)
    deprecated: bool = Field(default=False, exclude_if=blank)


class ObjectType(OntologyContract):
    id: str
    version: int = Field(default=1, ge=1)
    label: str
    properties: list[PropertyDefinition]
    description: str = Field(default="", max_length=1000, exclude_if=blank)
    implements: list[TypeRef] = Field(default_factory=list, max_length=10, exclude_if=blank)


class EndpointPair(OntologyContract):
    source: str
    target: str


class LinkType(OntologyContract):
    id: str
    version: int = Field(default=1, ge=1)
    label: str
    directional: bool = False
    allowed_pairs: list[EndpointPair]
    metadata: dict[str, JsonValue] = Field(default_factory=dict)
    description: str = Field(default="", max_length=1000, exclude_if=blank)
    source_label: str = Field(default="", max_length=120, exclude_if=blank)
    target_label: str = Field(default="", max_length=120, exclude_if=blank)
    cardinality: Cardinality = Field(
        default="many_to_many", exclude_if=lambda value: value == "many_to_many"
    )
    properties: list[PropertyDefinition] = Field(
        default_factory=list, max_length=50, exclude_if=blank
    )


RANGE_BASES = frozenset({"integer", "number", "date", "timestamp"})


class ValueType(OntologyContract):
    id: TypeSlug
    version: int = Field(default=1, ge=1)
    label: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    base: PropertyKind
    enum_values: list[str] | None = None
    pattern: str | None = None
    minimum: float | str | None = None
    maximum: float | str | None = None
    min_length: int | None = Field(default=None, ge=0)
    max_length: int | None = Field(default=None, ge=0)
    unit: str = Field(default="", max_length=40)

    @model_validator(mode="after")
    def facets_fit_base(self) -> Self:
        allowed = {
            "enum_values": self.base == "text",
            "pattern": self.base == "text",
            "min_length": self.base == "text",
            "max_length": self.base == "text",
            "minimum": self.base in RANGE_BASES,
            "maximum": self.base in RANGE_BASES,
            "unit": self.base in {"integer", "number"},
        }
        for facet, fits in allowed.items():
            if getattr(self, facet) not in (None, "") and not fits:
                raise ValueError(f"{facet} does not apply to {self.base} values")
        for bound in (self.minimum, self.maximum):
            if bound is not None and (type(bound) is str) != (self.base in {"date", "timestamp"}):
                raise ValueError("minimum and maximum must match the base kind")
        return self


class Interface(OntologyContract):
    id: TypeSlug
    version: int = Field(default=1, ge=1)
    label: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1000)
    properties: list[PropertyDefinition] = Field(min_length=1, max_length=50)


class SourceReference(OntologyContract):
    evidence_id: str
    version: int = Field(ge=1)
    sha256: str = Field(pattern="^[a-f0-9]{64}$")
    locator: str
    quote: str = Field(min_length=1, max_length=1500)


class ObjectRecord(OntologyContract):
    id: str = Field(min_length=1, max_length=80)
    type_id: str
    type_version: int = Field(default=1, ge=1)
    name: str = Field(min_length=1, max_length=500)
    description: str = ""
    properties: dict[str, PropertyValue] = Field(default_factory=dict)
    version: int = Field(default=1, ge=1)
    source: SourceReference | None = None
    # Blank or empty means "not stamped yet": the writer derives these from the candidates.
    name_source_id: str = Field(default="", max_length=100, exclude_if=blank)
    property_sources: dict[str, str] = Field(default_factory=dict, exclude_if=blank)
    pinned: dict[str, str] = Field(default_factory=dict, exclude_if=blank)
    # The description's own source, fixed when its text is written; blank without a description.
    description_source_id: str = Field(default="", max_length=100, exclude_if=blank)


class PropertyAssertion(OntologyContract):
    id: str
    object_id: str
    property_name: str
    value: PropertyValue
    source: SourceReference | None = Field(default=None, exclude_if=unset)
    state: Literal["source_assertion"] = "source_assertion"
    metadata: dict[str, JsonValue] = Field(default_factory=dict)
    data_source_id: str = Field(default="", max_length=100, exclude_if=blank)
    source_date: date | None = Field(default=None, exclude_if=unset)
    security_level: int | None = Field(default=None, ge=0, le=32767, exclude_if=unset)
    reference: str | None = Field(default=None, max_length=500, exclude_if=unset)
    recorded_at: str = Field(default="", max_length=40, exclude_if=blank)


class PropertySelection(OntologyContract):
    assertion_id: str = Field(min_length=1, max_length=500)
    expected_object_version: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=2000)


class DisplayValue(OntologyContract):
    present: bool
    value: PropertyValue = None


class PropertyChange(OntologyContract):
    object_name: str
    object_description: str = ""
    previous: DisplayValue
    assertion: PropertyAssertion
    object_name_source_id: str = Field(default="", exclude_if=blank)
    previous_source_id: str = Field(default="", exclude_if=blank)
    object_description_source_id: str = Field(default="", exclude_if=blank)


class PropertyDecision(OntologyContract):
    proposal_id: str
    selection: PropertySelection
    change: PropertyChange
    status: Literal["pending", "approved", "rejected"]
    proposed_by: str
    reviewed_by: str | None
    proposed_at: str | None
    reviewed_at: str | None


class LinkRecord(OntologyContract):
    id: str
    type_id: str
    type_version: int = Field(default=1, ge=1)
    source_id: str
    target_id: str
    evidence_ids: list[str] = Field(default_factory=list)
    version: int = Field(default=1, ge=1)
    source: SourceReference | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)
    properties: dict[str, PropertyValue] = Field(default_factory=dict, exclude_if=blank)
    data_source_id: str = Field(default="", max_length=100, exclude_if=blank)


class OntologySnapshot(OntologyContract):
    object_types: list[ObjectType]
    link_types: list[LinkType]
    objects: list[ObjectRecord]
    assertions: list[PropertyAssertion]
    links: list[LinkRecord]
    value_types: list[ValueType] = Field(default_factory=list, exclude_if=blank)
    interfaces: list[Interface] = Field(default_factory=list, exclude_if=blank)


class ObjectPage(OntologyContract):
    items: list[ObjectRecord]
    total: int
    offset: int
    limit: int


class Violation(OntologyContract):
    property: str
    rule: str
    message: str


class ObjectDetail(OntologyContract):
    object: ObjectRecord
    definition: ObjectType
    assertions: list[PropertyAssertion]
    links: list[LinkRecord]
    link_types: list[LinkType]
    property_decisions: list[PropertyDecision] = Field(default_factory=list)
    violations: list[Violation] = Field(default_factory=list)
    link_violations: dict[str, list[Violation]] = Field(default_factory=dict)
    type_status: TypeStatus = "active"
    value_types: list[ValueType] = Field(default_factory=list)
    source_labels: dict[str, str] = Field(default_factory=dict)


class ValidationResult(OntologyContract):
    valid: Literal[True] = True


class RecordVersion(OntologyContract):
    kind: Literal["object", "link", "assertion"]
    record_id: str
    version: int
    operation: Literal["created", "updated", "deleted", "restored"]
    payload: dict[str, JsonValue] | None
    actor: str
    cause_kind: str
    cause_id: str
    recorded_at: str


ChangeKind = Literal["compatible", "constraining", "refused"]
TypeSubject = Literal["object_type", "link_type", "value_type", "interface", "status"]
TypeDefinition = ObjectType | LinkType | ValueType | Interface
DEFINITIONS: dict[str, type[ObjectType] | type[LinkType] | type[ValueType] | type[Interface]] = {
    "object": ObjectType,
    "link": LinkType,
    "value": ValueType,
    "interface": Interface,
}


def typed_definition(kind: object, value: object) -> object:
    # Parse by kind: an object type's payload would also validate as an interface.
    contract = DEFINITIONS.get(str(kind))
    return contract.model_validate(value) if contract and isinstance(value, dict) else value


class ChangeReason(OntologyContract):
    path: str
    rule: str
    message: str
    kind: ChangeKind


class Classification(OntologyContract):
    kind: ChangeKind
    reasons: list[ChangeReason] = Field(default_factory=list)


class TypeChange(OntologyContract):
    subject: TypeSubject
    type_kind: TypeKind
    type_id: str = Field(min_length=1, max_length=80)
    base_version: int = Field(ge=0)
    before: TypeDefinition | None = None
    after: TypeDefinition | None = None
    status_before: TypeStatus | None = None
    status_after: TypeStatus | None = None
    classification: Classification
    reason: str = Field(min_length=3, max_length=2000)
    impact_at_proposal: dict[str, JsonValue] | None = None

    @model_validator(mode="before")
    @classmethod
    def definitions_by_kind(cls, data: object) -> object:
        if isinstance(data, dict):
            kind = data.get("type_kind")
            return {
                **data,
                **{k: typed_definition(kind, data[k]) for k in ("before", "after") if k in data},
            }
        return data

    @property
    def version(self) -> int:
        return self.after.version if self.after is not None else self.base_version


class ProposedChanges(OntologyContract):
    objects: list[ObjectRecord] = Field(default_factory=list, max_length=5)
    links: list[LinkRecord] = Field(default_factory=list, max_length=5)
    retire: list[LinkRecord] = Field(default_factory=list, max_length=5)
    tasks: list[str] = Field(default_factory=list, max_length=5)
    type_change: TypeChange | None = Field(default=None, exclude_if=unset)
