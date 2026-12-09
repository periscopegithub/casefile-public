from typing import Annotated, Final, Literal

from pydantic import Field

from harbor.ontology_contracts import PropertyValue
from harbor.schemas import Contract

# PostgreSQL text cannot hold NUL, so text with one is refused before any statement.
NO_NUL: Final = r"^[^\x00]*$"
TypeId = Annotated[str, Field(min_length=1, max_length=80, pattern=NO_NUL)]


class EntityQuery(Contract):
    type_id: TypeId
    q: str = Field(default="", max_length=200, pattern=NO_NUL)
    sort: str | None = Field(default=None, max_length=80)
    order: Literal["asc", "desc"] = "asc"
    page: int = Field(default=1, ge=1, le=10000)
    per_page: Literal[10, 25, 50] = 25


class EntityCell(Contract):
    value: PropertyValue
    source_label: str


class EntityRow(Contract):
    id: str
    type_id: str
    name: str
    cells: dict[str, EntityCell]


class EntityPage(Contract):
    items: list[EntityRow]
    total: int
    page: int
    per_page: int


class EntityHit(Contract):
    id: str
    type_id: str
    name: str


class EntitySearch(Contract):
    items: list[EntityHit] = Field(max_length=40)


class TypeCount(Contract):
    type_id: str
    label: str
    count: int


class DashboardKpis(Contract):
    types: list[TypeCount]
    links: int
    awaiting_my_approval: int
