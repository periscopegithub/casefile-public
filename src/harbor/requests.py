import re
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, JsonValue

from harbor.ontology_contracts import PropertySelection, TypeKind, TypeStatus, TypeSubject
from harbor.schemas import Contract

CALENDAR_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def calendar_date(value: object) -> object:
    """Only a YYYY-MM-DD string (or a date) is a source date; no timestamp or datetime coerces."""
    if value is None or (isinstance(value, date) and not isinstance(value, datetime)):
        return value
    if isinstance(value, str) and CALENDAR_DATE.fullmatch(value):
        return value
    raise ValueError("Give the source date as YYYY-MM-DD")


class RunRequest(Contract):
    question: str = Field(min_length=3, max_length=2000)
    mode: Literal["live", "evidence_search"] = "live"


class NoteRequest(Contract):
    body: str = Field(min_length=1, max_length=4000)


class TypeChangeRequest(Contract):
    subject: TypeSubject
    type_kind: TypeKind
    type_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,79}$")
    base_version: int = Field(ge=0)
    definition: dict[str, JsonValue] | None = None
    status: TypeStatus | None = None
    reason: str = Field(min_length=3, max_length=2000)


class AssistantOriginRequest(Contract):
    kind: Literal["assistant"]
    conversation_id: str = Field(min_length=1, max_length=80)
    turn_id: str = Field(min_length=1, max_length=80)


class ProposalRequest(Contract):
    title: str = Field(min_length=3, max_length=200)
    action: str = Field(pattern=r"^[a-z][a-z0-9_]{1,59}$")
    action_version: int | None = Field(default=None, ge=1)
    target_id: str = Field(default="", max_length=80)
    other_id: str = Field(default="", max_length=80)
    expected_version: int = Field(ge=1)
    evidence_ids: list[str] = Field(default_factory=list, max_length=20)
    idempotency_key: str = Field(min_length=8, max_length=100)
    property_selection: PropertySelection | None = None
    parameters: dict[str, Annotated[str, Field(max_length=2000)]] = Field(
        default_factory=dict, max_length=10
    )
    quote: str | None = Field(default=None, min_length=1, max_length=1500)
    type_change: TypeChangeRequest | None = None
    origin: AssistantOriginRequest | None = None
    source_date: Annotated[date | None, BeforeValidator(calendar_date)] = None


class ReviewRequest(Contract):
    decision: Literal["approved", "rejected"]
