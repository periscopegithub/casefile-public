from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, fields
from typing import TYPE_CHECKING, Annotated, ClassVar, Final, Literal, Self, get_origin

from annotated_types import MaxLen, MinLen
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StringConstraints,
    field_validator,
    model_validator,
)

from harbor.auth import Identity, Member
from harbor.view_contracts import VIEW_KINDS, ViewKind

if TYPE_CHECKING:
    from harbor.analytical_contracts import NextStep

ActionKind = Literal["navigate", "present", "propose", "ask"]
RecordKind = Literal["objects", "links", "evidence", "proposals", "object_types", "link_types"]

ID_MIN: Final = 1
ID_MAX: Final = 80
Id = Annotated[str, StringConstraints(min_length=ID_MIN, max_length=ID_MAX)]


@dataclass(frozen=True, slots=True)
class RecordIds:
    objects: frozenset[str] = frozenset()
    links: frozenset[str] = frozenset()
    evidence: frozenset[str] = frozenset()
    proposals: frozenset[str] = frozenset()
    object_types: frozenset[str] = frozenset()
    link_types: frozenset[str] = frozenset()

    def __or__(self, other: RecordIds) -> RecordIds:
        return RecordIds(
            *(getattr(self, f.name) | getattr(other, f.name) for f in fields(RecordIds))
        )

    def of(self, kind: RecordKind) -> frozenset[str]:
        return getattr(self, kind)


class ActionParams(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    REFS: ClassVar[dict[str, RecordKind]] = {}


def distinct(ids: list[str]) -> list[str]:
    if len(set(ids)) != len(ids):
        raise ValueError("ids must be distinct")
    return ids


class ObjectParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"object_id": "objects"}
    object_id: Id


class EntitiesParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"type_id": "object_types"}
    type_id: Id
    q: str | None = Field(default=None, min_length=1, max_length=200)


class CompareParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"object_ids": "objects"}
    object_ids: list[Id] = Field(min_length=2, max_length=10)
    _distinct = field_validator("object_ids")(distinct)


class ObjectListParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"object_ids": "objects"}
    object_ids: list[Id] = Field(min_length=1, max_length=10)
    _distinct = field_validator("object_ids")(distinct)


class ReviewParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"proposal_id": "proposals"}
    proposal_id: Id | None = None


class SourceParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"evidence_id": "evidence"}
    evidence_id: Id


class PathParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"from_id": "objects", "to_id": "objects"}
    from_id: Id
    to_id: Id

    @model_validator(mode="after")
    def ends_differ(self) -> Self:
        if self.from_id == self.to_id:
            raise ValueError("the two ends must differ")
        return self


class TypeFilterParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"type_ids": "object_types"}
    type_ids: list[Id] = Field(min_length=1, max_length=20)
    _distinct = field_validator("type_ids")(distinct)


class LinkProposalParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {
        "source_id": "objects",
        "target_id": "objects",
        "link_type_id": "link_types",
    }
    source_id: Id
    target_id: Id
    link_type_id: Id | None = None

    @model_validator(mode="after")
    def ends_differ(self) -> Self:
        if self.source_id == self.target_id:
            raise ValueError("the two ends must differ")
        return self


class EntityProposalParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"type_id": "object_types"}
    type_id: Id | None = None


class RetireLinkParams(ActionParams):
    REFS: ClassVar[dict[str, RecordKind]] = {"link_id": "links"}
    link_id: Id


class TaskParams(ActionParams):
    title: str = Field(min_length=1, max_length=120)

    @field_validator("title")
    @classmethod
    def not_blank(cls, title: str) -> str:
        if not title.strip():
            raise ValueError("title must not be blank")
        return title.strip()


class AskParams(ActionParams):
    question: str = Field(min_length=3, max_length=300)


@dataclass(frozen=True, slots=True)
class UiAction:
    id: str
    kind: ActionKind
    params: type[ActionParams]
    views: frozenset[ViewKind | None]


ALL: Final[frozenset[ViewKind | None]] = frozenset((*VIEW_KINDS, None))
ADMIN_VIEWS: Final[frozenset[ViewKind | None]] = frozenset(
    ("admin.org", "admin.users", "admin.team", "settings.ai")
)
ENTITY_VIEWS: Final[frozenset[ViewKind | None]] = frozenset(
    ("entities.list", "entities.detail", "entities.compare")
)
GRAPH: Final[frozenset[ViewKind | None]] = frozenset(("graph",))

CATALOG: Final[tuple[UiAction, ...]] = (
    UiAction("open_entity", "navigate", ObjectParams, ALL),
    UiAction("open_entities", "navigate", EntitiesParams, ALL),
    UiAction("open_compare", "navigate", CompareParams, ENTITY_VIEWS | GRAPH),
    UiAction("open_graph", "navigate", ObjectListParams, ALL),
    UiAction("open_review", "navigate", ReviewParams, ALL),
    UiAction("open_source", "navigate", SourceParams, ALL),
    UiAction("graph_expand", "present", ObjectParams, GRAPH),
    UiAction("graph_find_path", "present", PathParams, GRAPH),
    UiAction("graph_filter_types", "present", TypeFilterParams, GRAPH),
    UiAction("graph_select", "present", ObjectListParams, GRAPH),
    UiAction(
        "propose_link",
        "propose",
        LinkProposalParams,
        frozenset(("entities.detail", "entities.compare", "graph")),
    ),
    UiAction("propose_entity", "propose", EntityProposalParams, ENTITY_VIEWS),
    UiAction("propose_change", "propose", ObjectParams, frozenset(("entities.detail",))),
    UiAction(
        "propose_retire_link", "propose", RetireLinkParams, frozenset(("entities.detail", "graph"))
    ),
    UiAction("propose_task", "propose", TaskParams, ALL - ADMIN_VIEWS),
    UiAction("ask", "ask", AskParams, ALL),
)
ACTIONS: Final[dict[str, UiAction]] = {action.id: action for action in CATALOG}
REFS: Final[dict[str, RecordKind]] = {
    name: kind for action in CATALOG for name, kind in action.params.REFS.items()
}


def can_propose(member: Identity | None) -> bool:
    return isinstance(member, Member) and member.team is not None


def available_actions(view_kind: ViewKind | None, member: Identity | None) -> tuple[str, ...]:
    proposer = can_propose(member)
    return tuple(
        action.id
        for action in CATALOG
        if view_kind in action.views and (action.kind != "propose" or proposer)
    )


def strings(value: JsonValue) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        yield from (item for item in value if isinstance(item, str))


def named_records(data: JsonValue) -> RecordIds:
    found: dict[RecordKind, set[str]] = {
        "objects": set(),
        "links": set(),
        "evidence": set(),
        "proposals": set(),
        "object_types": set(),
        "link_types": set(),
    }
    pending: list[JsonValue] = [data]
    while pending:
        value = pending.pop()
        if isinstance(value, list):
            pending.extend(value)
            continue
        if not isinstance(value, dict):
            continue
        source, target = value.get("source_id"), value.get("target_id")
        if isinstance(source, str) and isinstance(target, str):
            found["objects"].update((source, target))
            link = value.get("link_id") or value.get("id")
            if isinstance(link, str):
                found["links"].add(link)
            if isinstance(kind := value.get("type_id"), str):
                found["link_types"].add(kind)
        elif isinstance(ident := value.get("id"), str) and isinstance(
            kind := value.get("type_id"), str
        ):
            found["objects"].add(ident)
            found["object_types"].add(kind)
        for key in ("object_id", "other_object_id", "from_id", "to_id"):
            if isinstance(ident := value.get(key), str):
                found["objects"].add(ident)
        if isinstance(link := value.get("link_id"), str):
            found["links"].add(link)
        if isinstance(evidence := value.get("evidence_id"), str):
            found["evidence"].add(evidence)
        for key in ("object_ids", "entity_ids"):
            if isinstance(ids := value.get(key), list):
                found["objects"].update(item for item in ids if isinstance(item, str))
        pending.extend(value.values())
    return RecordIds(**{kind: frozenset(ids) for kind, ids in found.items()})


def step_records(step: NextStep) -> RecordIds:
    action = ACTIONS.get(step.action)
    refs = action.params.REFS if action is not None else REFS
    found: dict[RecordKind, set[str]] = {}
    for name, value in step.params.items():
        if (kind := refs.get(name)) is not None:
            found.setdefault(kind, set()).update(strings(value))
    return RecordIds(**{kind: frozenset(ids) for kind, ids in found.items()})


def param_specs(action: UiAction) -> list[dict[str, JsonValue]]:
    specs: list[dict[str, JsonValue]] = []
    for name, info in action.params.model_fields.items():
        record = action.params.REFS.get(name)
        bounds = {type(item): item for item in info.metadata}
        many = get_origin(info.annotation) is list
        if record is not None and not many:
            kind, low, high = "id", ID_MIN, ID_MAX
        else:
            kind = "ids" if many else "text"
            low, high = bounds[MinLen].min_length, bounds[MaxLen].max_length
        specs.append(
            {
                "name": name,
                "type": kind,
                "record": record,
                "required": info.is_required(),
                "min": low,
                "max": high,
            }
        )
    return specs


def signatures() -> str:
    def signature(spec: dict[str, JsonValue]) -> str:
        if spec["type"] == "ids":
            return f"{spec['name']} {spec['min']}-{spec['max']}"
        return f"{spec['name']}" if spec["required"] else f"{spec['name']}?"

    return "; ".join(
        f"{action.id}({', '.join(signature(spec) for spec in param_specs(action))})"
        for action in CATALOG
    )


def describe() -> list[dict[str, JsonValue]]:
    return [
        {
            "id": action.id,
            "kind": action.kind,
            "capability": "team" if action.kind == "propose" else "member",
            "views": [kind for kind in VIEW_KINDS if kind in action.views],
            "without_view": None in action.views,
            "params": list(param_specs(action)),
        }
        for action in CATALOG
    ]
