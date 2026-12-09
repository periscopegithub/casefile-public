from collections.abc import Mapping
from typing import Annotated, Any, Final, Literal, Self, TypeAlias

from pydantic import Field

from harbor.ontology_contracts import LinkType, ObjectType, OntologyContract

Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,59}$")]
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
Label = Annotated[str, Field(min_length=1, max_length=80)]
Value = Annotated[str, Field(max_length=200)]
ParameterKind = Literal["text", "object", "link", "task", "object_type", "link_type"]
ReviewPolicy = Literal["approver", "automatic"]
LEGACY_REVIEW: Final = frozenset({"any_reviewer", "other_reviewer"})
Entry = Literal["dialog", "property_panel", "graph_pair", "graph_link", "evidence", "types"]
BUILTIN_OPS = frozenset(
    {"complete_task", "merge_entities", "unmerge_entities", "select_property_value", "change_type"}
)


class Parameter(OntologyContract):
    name: Name
    label: Label
    kind: ParameterKind
    required: bool = True
    max_length: int = Field(default=500, ge=1, le=2000)
    object_types: list[Slug] = Field(default_factory=list, max_length=20)
    link_types: list[Slug] = Field(default_factory=list, max_length=20)


class CreateObjectEdit(OntologyContract):
    op: Literal["create_object"]
    type: Value
    name: Value
    properties: dict[Name, Value] = Field(default_factory=dict, max_length=20)


class CreateLinkEdit(OntologyContract):
    op: Literal["create_link"]
    type: Value
    source: Value
    target: Value


class RetireLinkEdit(OntologyContract):
    op: Literal["retire_link"]
    link: Value


class CreateTaskEdit(OntologyContract):
    op: Literal["create_task"]
    title: Value = ""


class BuiltinEdit(OntologyContract):
    op: Literal[
        "complete_task",
        "merge_entities",
        "unmerge_entities",
        "select_property_value",
        "change_type",
    ]


Edit: TypeAlias = Annotated[
    CreateObjectEdit | CreateLinkEdit | RetireLinkEdit | CreateTaskEdit | BuiltinEdit,
    Field(discriminator="op"),
]


class EvidencePolicy(OntologyContract):
    min_sources: int = Field(default=0, ge=0, le=5)
    quote_required: bool = False


def upgrade_definition(payload: Mapping[str, Any]) -> dict[str, Any]:
    """A stored or archived definition in today's shape: no proposers, the approver policy."""
    upgraded = {key: value for key, value in payload.items() if key != "proposers"}
    if upgraded.get("review") in LEGACY_REVIEW:
        upgraded["review"] = "approver"
    return upgraded


class ActionTypeDefinition(OntologyContract):
    id: Slug
    version: int = Field(default=1, ge=1)
    label: Label
    description: str = Field(default="", max_length=500)
    parameters: list[Parameter] = Field(default_factory=list, max_length=10)
    edits: list[Edit] = Field(min_length=1, max_length=5)
    review: ReviewPolicy = "approver"
    evidence: EvidencePolicy = Field(default_factory=EvidencePolicy)
    entry: Entry = "dialog"

    @classmethod
    def stored(cls, payload: Mapping[str, Any]) -> Self:
        return cls.model_validate(upgrade_definition(payload))


class ActionTypeEntry(OntologyContract):
    definition: ActionTypeDefinition
    draft: ActionTypeDefinition | None = None
    builtin: bool
    active_version: int | None
    latest_version: int


class SaveActionType(OntologyContract):
    request_id: Annotated[str, Field(min_length=8, max_length=80)]
    definition: ActionTypeDefinition


class ActionTypeActivation(OntologyContract):
    version: int | None
    previous_version: int | None
    proposed_by: str | None
    approved_by: str
    at: str


class ActivateActionType(OntologyContract):
    request_id: Annotated[str, Field(min_length=8, max_length=80)]
    version: int | None = Field(ge=1)
    expected_active_version: int | None = Field(ge=1)


class DefinitionError(ValueError):
    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path
        self.message = message


def changes_graph(definition: ActionTypeDefinition) -> bool:
    return any(
        isinstance(edit, CreateObjectEdit | CreateLinkEdit | RetireLinkEdit)
        for edit in definition.edits
    )


def validate_definition(
    definition: ActionTypeDefinition,
    object_types: Mapping[str, ObjectType],
    link_types: Mapping[str, LinkType],
    *,
    builtin: bool = False,
    structural: bool = False,
    deprecated: frozenset[str] = frozenset(),
) -> None:
    """Check a definition against the current object and link types.

    With structural=True the type checks are skipped: a saved version stays valid
    history even after the types move on.

    `object_types` and `link_types` map each type id to its latest version.
    """
    parameters = {p.name: p for p in definition.parameters}
    if len(parameters) != len(definition.parameters):
        raise DefinitionError("parameters", "Parameter names must be distinct")
    for index, parameter in enumerate(definition.parameters):
        for type_id in parameter.object_types:
            if not structural and type_id not in object_types:
                raise DefinitionError(f"parameters.{index}.object_types", f"Unknown {type_id}")
        for type_id in parameter.link_types:
            if not structural and type_id not in link_types:
                raise DefinitionError(f"parameters.{index}.link_types", f"Unknown {type_id}")

    def reference(
        path: str, value: str, kinds: set[str], *, optional: bool = False
    ) -> Parameter | None:
        if not value.startswith("$"):
            return None
        parameter = parameters.get(value[1:])
        if parameter is None or parameter.kind not in kinds:
            raise DefinitionError(path, f"{value} is not a parameter of kind {sorted(kinds)}")
        if not optional and not parameter.required:
            raise DefinitionError(path, f"{value} must be a required parameter")
        return parameter

    def literal_or_text(path: str, value: str, *, optional: bool = False) -> None:
        if value.startswith("@"):
            raise DefinitionError(path, "Only link endpoints may name an edit")
        reference(path, value, {"text"}, optional=optional)

    endpoint_types: dict[int, set[str]] = {}
    for index, edit in enumerate(definition.edits):
        path = f"edits.{index}"
        match edit:
            case BuiltinEdit():
                if not builtin:
                    raise DefinitionError(f"{path}.op", f"{edit.op} is reserved for built-ins")
            case CreateTaskEdit():
                literal_or_text(f"{path}.title", edit.title)
            case CreateObjectEdit():
                chosen = reference(f"{path}.type", edit.type, {"object_type"})
                if chosen is None and not structural and edit.type not in object_types:
                    raise DefinitionError(f"{path}.type", f"Unknown object type {edit.type}")
                if chosen is None and not structural and edit.type in deprecated:
                    raise DefinitionError(f"{path}.type", "This type is deprecated")
                literal_or_text(f"{path}.name", edit.name)
                if chosen is None and not structural:
                    found = {p.name: p for p in object_types[edit.type].properties}
                    for name in edit.properties:
                        if name not in found:
                            raise DefinitionError(f"{path}.properties", f"Unknown property {name}")
                        if found[name].deprecated:
                            raise DefinitionError(
                                f"{path}.properties.{name}", "This property is retired"
                            )
                for name, value in edit.properties.items():
                    literal_or_text(f"{path}.properties.{name}", value, optional=True)
                endpoint_types[index] = set() if chosen else {edit.type}
            case CreateLinkEdit():
                chosen = reference(f"{path}.type", edit.type, {"link_type"})
                if chosen is None and not structural and edit.type not in link_types:
                    raise DefinitionError(f"{path}.type", f"Unknown link type {edit.type}")
                if chosen is None and not structural and edit.type in deprecated:
                    raise DefinitionError(f"{path}.type", "This type is deprecated")
                sides: list[set[str]] = []
                for side, value in (("source", edit.source), ("target", edit.target)):
                    if value.startswith("@"):
                        number = value[1:]
                        if not number.isdigit() or int(number) not in endpoint_types:
                            raise DefinitionError(
                                f"{path}.{side}", f"{value} must name an earlier create_object"
                            )
                        sides.append(endpoint_types[int(number)])
                    else:
                        endpoint = reference(f"{path}.{side}", value, {"object"})
                        if endpoint is None:
                            raise DefinitionError(f"{path}.{side}", "Endpoints must be parameters")
                        sides.append(set(endpoint.object_types))
                if chosen is None and not structural:
                    pairs = link_types[edit.type].allowed_pairs
                    if not any(
                        (not sides[0] or pair.source in sides[0])
                        and (not sides[1] or pair.target in sides[1])
                        for pair in pairs
                    ):
                        raise DefinitionError(
                            path, f"No allowed pair of {edit.type} fits these endpoints"
                        )
            case RetireLinkEdit():
                if reference(f"{path}.link", edit.link, {"link"}) is None:
                    raise DefinitionError(f"{path}.link", "The link must be a parameter")
    if not structural and changes_graph(definition) and definition.evidence.min_sources > 1:
        raise DefinitionError("evidence.min_sources", "A proof cites one source")
    if definition.review == "automatic" and any(
        not isinstance(edit, CreateTaskEdit) for edit in definition.edits
    ):
        raise DefinitionError("review", "Only task-only types may be approved automatically")
