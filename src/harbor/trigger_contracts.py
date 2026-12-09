from collections.abc import Mapping
from typing import Annotated, Literal, TypeAlias

from pydantic import Field

from harbor.action_contracts import (
    ActionTypeDefinition,
    CreateLinkEdit,
    CreateObjectEdit,
    CreateTaskEdit,
    DefinitionError,
    Label,
    Name,
    RetireLinkEdit,
    Slug,
)
from harbor.object_set_contracts import OPERATORS, BaseSet, ObjectSet
from harbor.ontology_contracts import LinkType, ObjectType, OntologyContract

TriggerStatus = Literal["inactive", "active", "paused"]
PauseReason = Literal["activator-lost", "flood", "definition-invalid", "effect-failed"]
Outcome = Literal["proposed", "approved", "skipped", "refused"]
OBJECT = "$object"
LINK = "$link"
LITERAL_KINDS = frozenset({"text", "object_type", "link_type"})
PROPOSABLE = (CreateTaskEdit, CreateObjectEdit, CreateLinkEdit, RetireLinkEdit)


class EntersSet(OntologyContract):
    kind: Literal["enters_set"]


class PropertyChanged(OntologyContract):
    kind: Literal["property_changed"]
    properties: list[Name] = Field(min_length=1, max_length=5)


class LinkCreated(OntologyContract):
    kind: Literal["link_created"]
    link_type: Slug


Condition: TypeAlias = Annotated[
    EntersSet | PropertyChanged | LinkCreated, Field(discriminator="kind")
]


class ProposeEffect(OntologyContract):
    action: Slug
    title: Annotated[str, Field(min_length=3, max_length=120)]
    parameters: dict[Name, Annotated[str, Field(max_length=200)]] = Field(
        default_factory=dict, max_length=10
    )
    cite_source: bool = False


class TriggerDefinition(OntologyContract):
    id: Slug
    version: int = Field(default=1, ge=1)
    label: Label
    description: str = Field(default="", max_length=500)
    watch: ObjectSet
    condition: Condition
    effect: ProposeEffect
    max_per_hour: int = Field(default=100, ge=1, le=100)


class TriggerEntry(OntologyContract):
    definition: TriggerDefinition
    draft: TriggerDefinition | None = None
    active_version: int | None
    latest_version: int
    status: TriggerStatus
    paused_reason: PauseReason | None = None
    activated_by: str | None = None
    revision: int
    last_fired_at: str | None = None


class TriggerFiring(OntologyContract):
    id: str
    trigger_id: str
    version: int
    at: str
    object_id: str | None = None
    link_id: str | None = None
    outcome: Outcome
    detail: str = ""
    proposal_id: str | None = None


class SaveTrigger(OntologyContract):
    request_id: Annotated[str, Field(min_length=8, max_length=80)]
    definition: TriggerDefinition


class ActivateTrigger(OntologyContract):
    request_id: Annotated[str, Field(min_length=8, max_length=80)]
    version: int | None = Field(ge=1)
    expected_active_version: int | None = Field(ge=1)


def watched_type(definition: TriggerDefinition) -> str:
    watch = definition.watch
    return watch.types[0] if isinstance(watch, BaseSet) and len(watch.types) == 1 else ""


def validate_trigger(
    definition: TriggerDefinition,
    *,
    object_types: Mapping[str, ObjectType],
    link_types: Mapping[str, LinkType],
    deprecated: frozenset[str],
    action: ActionTypeDefinition | None,
) -> None:
    watch = definition.watch
    if not isinstance(watch, BaseSet):
        raise DefinitionError("watch", "Triggers watch a base object set")
    type_id = watched_type(definition)
    if not type_id:
        raise DefinitionError("watch.types", "Watch exactly one object type")
    watched = object_types.get(type_id)
    if watched is None:
        raise DefinitionError("watch.types.0", "Unknown object type")
    if type_id in deprecated:
        raise DefinitionError("watch.types.0", "This type is deprecated")
    properties = {p.name: p for p in watched.properties}
    for index, item in enumerate(watch.filters):
        found = properties.get(item.property)
        path = f"watch.filters.{index}.property"
        if found is None:
            raise DefinitionError(path, f"{type_id} has no property {item.property}")
        if found.deprecated:
            raise DefinitionError(path, "This property is retired")
        if item.op not in OPERATORS[found.kind]:
            raise DefinitionError(
                f"watch.filters.{index}.op", f"{item.op} does not fit {found.kind}"
            )
    for index, linked in enumerate(watch.linked_to):
        if linked.link_type not in link_types:
            raise DefinitionError(f"watch.linked_to.{index}.link_type", "Unknown link type")
    condition = definition.condition
    if isinstance(condition, PropertyChanged):
        for index, name in enumerate(condition.properties):
            found = properties.get(name)
            if found is None or found.deprecated:
                raise DefinitionError(
                    f"condition.properties.{index}", f"{type_id} has no current property {name}"
                )
    if isinstance(condition, LinkCreated):
        link = link_types.get(condition.link_type)
        if link is None:
            raise DefinitionError("condition.link_type", "Unknown link type")
        if not any(type_id in (p.source, p.target) for p in link.allowed_pairs):
            raise DefinitionError(
                "condition.link_type", f"This link type does not connect to {type_id}"
            )
    validate_effect(definition, action, link=isinstance(condition, LinkCreated), watched=type_id)


def validate_effect(
    definition: TriggerDefinition, action: ActionTypeDefinition | None, *, link: bool, watched: str
) -> None:
    effect = definition.effect
    if action is None:
        raise DefinitionError("effect.action", "Choose an active action type")
    if not all(isinstance(edit, PROPOSABLE) for edit in action.edits):
        raise DefinitionError("effect.action", "This action cannot be proposed by a trigger")
    if action.evidence.min_sources > 0 and not effect.cite_source:
        raise DefinitionError(
            "effect.cite_source", "This action needs evidence; cite the change's source"
        )
    parameters = {p.name: p for p in action.parameters}
    for name, binding in effect.parameters.items():
        path = f"effect.parameters.{name}"
        parameter = parameters.get(name)
        if parameter is None:
            raise DefinitionError(path, f"{action.label} has no parameter {name}")
        if binding == OBJECT:
            if parameter.kind != "object":
                raise DefinitionError(path, "The object can only fill an object parameter")
            if parameter.object_types and watched not in parameter.object_types:
                raise DefinitionError(path, f"This parameter does not accept {watched}")
        elif binding == LINK:
            if not link:
                raise DefinitionError(path, "The link is available only to link triggers")
            if parameter.kind != "link":
                raise DefinitionError(path, "The link can only fill a link parameter")
        elif binding.startswith("$"):
            raise DefinitionError(path, "Unknown binding")
        elif parameter.kind not in LITERAL_KINDS:
            raise DefinitionError(path, "Bind the object or the link to this parameter")
    for name, parameter in parameters.items():
        if parameter.required and name not in effect.parameters:
            raise DefinitionError(f"effect.parameters.{name}", "This parameter needs a value")
