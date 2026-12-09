"""D14 presentation: labels, colours, icons and columns for the registered types."""

from collections.abc import Iterable
from functools import cache
from importlib.resources import files
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from harbor import type_store
from harbor.auth import Member, identify, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_contracts import LinkType, ObjectType
from harbor.schemas import Contract
from harbor.type_contracts import TypeRegistry

Category = Literal["object", "event", "document"]
DEFAULT_CATEGORY: Final = "object"
DEFAULT_COLOR: Final = "#6b7280"
DEFAULT_ICON: Final = "Circle"
DEFAULT_COLUMNS: Final = 4


class PresentationColumn(Contract):
    property: str
    label: str
    sortable: bool


class TypePresentation(Contract):
    label: str
    plural: str
    category: Category
    color: str = Field(pattern=r"^#[0-9a-f]{6}$")
    icon: str
    columns: list[PresentationColumn]
    search_fields: list[str]
    display_field: str


class LinkPresentation(Contract):
    label: str


class Presentation(Contract):
    object_types: dict[str, TypePresentation]
    link_types: dict[str, LinkPresentation]


@cache
def load_presentation() -> Presentation:
    path = files("harbor").joinpath("data", "ontograph-seed", "presentation.json")
    return Presentation.model_validate_json(path.read_text(encoding="utf-8"))


def default_presentation(definition: ObjectType) -> TypePresentation:
    named = [p for p in definition.properties if p.name != "name"][:DEFAULT_COLUMNS]
    return TypePresentation(
        label=definition.label,
        plural=definition.label,
        category=DEFAULT_CATEGORY,
        color=DEFAULT_COLOR,
        icon=DEFAULT_ICON,
        columns=[
            PresentationColumn(property="name", label="Name", sortable=True),
            *[PresentationColumn(property=p.name, label=p.label, sortable=False) for p in named],
        ],
        search_fields=["name"],
        display_field="name",
    )


def presentation_of(definition: ObjectType) -> TypePresentation:
    """The file's presentation of this type, else the D14 default (Task 17 D-17)."""
    return load_presentation().object_types.get(definition.id) or default_presentation(definition)


def usable_keys(keys: Iterable[str], definition: ObjectType) -> list[str]:
    """D-5: "name", or a property the definition declares; order kept, duplicates dropped."""
    declared = {p.name for p in definition.properties}
    usable: list[str] = []
    for key in keys:
        if key not in usable and (key == "name" or key in declared):
            usable.append(key)
    return usable


def presentation_for(registry: TypeRegistry) -> Presentation:
    configured = load_presentation()
    objects = {
        e.id: e.definition for e in registry.object_types if isinstance(e.definition, ObjectType)
    }
    links = {e.id: e.definition for e in registry.link_types if isinstance(e.definition, LinkType)}
    object_order = [i for i in configured.object_types if i in objects]
    object_order += [i for i in objects if i not in configured.object_types]
    link_order = [i for i in configured.link_types if i in links]
    link_order += [i for i in links if i not in configured.link_types]
    return Presentation(
        object_types={i: presentation_of(objects[i]) for i in object_order},
        link_types={
            i: configured.link_types.get(i) or LinkPresentation(label=links[i].label)
            for i in link_order
        },
    )


def create_presentation_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/presentation")

    async def identity(request: Request) -> Member:
        signed = await identify(request, settings)
        async with database.sessions() as session:
            return await require_member(session, signed)

    @router.get("")
    async def presentation(user: Annotated[Member, Depends(identity)]) -> Presentation:
        async with database.sessions() as session:
            registry = await type_store.load_registry(session)
        return presentation_for(registry)

    return router
