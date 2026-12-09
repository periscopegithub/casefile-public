"""Compare 2-10, timeline and source-document contracts (Task 18)."""

from typing import Annotated, Literal

from pydantic import Field

from harbor.entity_contracts import NO_NUL
from harbor.ontology_contracts import OntologyContract, PropertyValue
from harbor.schemas import Contract


class CompareManyRequest(OntologyContract):
    # No length bound: the route answers the count with its own sentence.
    object_ids: list[Annotated[str, Field(pattern=NO_NUL)]]


class CompareEntity(OntologyContract):
    id: str
    type_id: str
    name: str


class CompareValue(OntologyContract):
    object_id: str
    value: PropertyValue
    source_label: str
    source_date: str | None


class CompareRow(OntologyContract):
    property: str
    label: str
    values: list[CompareValue | None]


class ComparePath(OntologyContract):
    objects: list[CompareEntity]
    link_ids: list[str]


class ComparePair(OntologyContract):
    status: Literal["found", "no_path", "limit_reached"]
    paths: list[ComparePath]
    common_neighbours: list[CompareEntity] = Field(max_length=100)
    common_truncated: bool


class CompareMany(OntologyContract):
    objects: list[CompareEntity]
    rows: list[CompareRow]
    pair: ComparePair | None = Field(default=None, exclude_if=lambda pair: pair is None)


class TimelineEntry(OntologyContract):
    link_id: str
    type_id: str
    label: str
    direction: Literal["outgoing", "incoming", "undirected"]
    other: CompareEntity
    date: str | None
    source_label: str


class Timeline(OntologyContract):
    items: list[TimelineEntry] = Field(max_length=500)
    truncated: bool


class SourceItem(Contract):
    id: str
    title: str
    kind: Literal["text", "csv", "pdf"]
    occurred_at: str
    source_label: str


class SourcePage(Contract):
    items: list[SourceItem]
    total: int
    page: int
    per_page: int


class SourceDocument(Contract):
    id: str
    title: str
    kind: Literal["text", "csv", "pdf"]
    content: str
    occurred_at: str
    locator: str
    version: int
    sha256: str
    file_sha256: str
    entity_ids: list[str]
    data_source_id: str
    source_label: str
