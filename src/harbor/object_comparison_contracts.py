from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from harbor.ontology_contracts import OntologyContract, PropertyValue

ObjectId = Annotated[str, Field(min_length=1, max_length=80)]
Classification = Literal["same", "different", "left_only", "right_only"]


class ComparisonRequest(OntologyContract):
    left_id: ObjectId
    right_id: ObjectId

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if self.left_id == self.right_id:
            raise ValueError("Choose two different objects")
        return self


# A stored source reference as recorded; assertion_id is None for an object's or link's own
# source. Quotes are not re-read from evidence here.
class ValueSource(OntologyContract):
    assertion_id: str | None
    evidence_id: str
    evidence_version: int
    locator: str
    quote: str


class ValueCell(OntologyContract):
    value: PropertyValue
    sources: list[ValueSource] = Field(max_length=5)
    # Distinct values that the reader's other candidates record for this property.
    other_values: int = Field(ge=0)


class PropertyRow(OntologyContract):
    property: str
    classification: Classification
    left: ValueCell | None
    right: ValueCell | None


class ObjectSummary(OntologyContract):
    id: str
    name: str
    type_id: str
    type_version: int
    version: int
    source: ValueSource | None


class NeighbourRef(OntologyContract):
    id: str
    name: str
    type_id: str
    source: ValueSource | None
    # In process only: the evidence and source ids of the visible links joining this object to
    # either compared object, for the assistant's retrieval lineage. Never serialised.
    lineage: tuple[str, ...] = Field(default=(), exclude=True)


class LinkSummary(OntologyContract):
    id: str
    type_id: str
    source_id: str
    target_id: str
    evidence_ids: list[str]
    source: ValueSource | None


# links_truncated: an object had more links than were read, or more direct links than are
# listed, so both lists may be incomplete. linked_truncated: more objects are linked to both
# than are listed.
class ObjectComparison(OntologyContract):
    left: ObjectSummary
    right: ObjectSummary
    rows: list[PropertyRow]
    linked_to_both: list[NeighbourRef] = Field(max_length=100)
    linked_truncated: bool
    direct_links: list[LinkSummary] = Field(max_length=20)
    links_truncated: bool
