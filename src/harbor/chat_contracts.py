from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from harbor.analytical_contracts import AnalyticalContext
from harbor.schemas import Contract, Run
from harbor.view_contracts import AskedFrom, ViewContext

TurnRelation = Literal["edit", "regenerate"]


class Conversation(Contract):
    id: str
    title: str
    created_at: str
    updated_at: str


class CreateConversation(Contract):
    title: str = Field(default="New conversation", min_length=1, max_length=100)


class SendTurn(Contract):
    question: str = Field(min_length=3, max_length=2000)
    mode: Literal["live", "evidence_search", "personal"] = "evidence_search"
    analytical_context: AnalyticalContext | None = None
    selected_ids: list[str] = Field(default_factory=list, max_length=5)
    request_id: UUID
    # The finished turn this question edits or reruns; left out when it names none.
    source_turn_id: str | None = Field(default=None, max_length=36, exclude_if=lambda v: v is None)
    source_relation: TurnRelation | None = Field(default=None, exclude_if=lambda v: v is None)
    view: ViewContext | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def whole_source(self) -> Self:
        if (self.source_turn_id is None) != (self.source_relation is None):
            raise ValueError("Give both source_turn_id and source_relation, or neither")
        return self


class ChatObject(Contract):
    id: str
    name: str


class TurnSource(Contract):
    relation: TurnRelation
    turn_id: str
    # None while the reader cannot see that turn.
    sequence: int | None


class ChatTurn(Contract):
    id: str
    sequence: int
    selected_objects: list[ChatObject]
    related_objects: list[ChatObject]
    run: Run
    failure_code: str | None = Field(default=None, exclude_if=lambda v: v is None)
    # Stored with the turn; only the source's sequence is read for the reader.
    source: TurnSource | None = Field(default=None, exclude_if=lambda v: v is None)
    asked_from: AskedFrom | None = Field(default=None, exclude_if=lambda v: v is None)


class HiddenTurn(Contract):
    id: str
    sequence: int
    hidden: Literal[True] = True
    notice: Literal["This turn is no longer available."] = "This turn is no longer available."


class ConversationDetail(Contract):
    conversation: Conversation
    turns: list[ChatTurn | HiddenTurn]
    # The highest sequence before hiding, so the reader can tell that later turns are hidden.
    last_sequence: int = Field(default=0, ge=0, exclude_if=lambda v: v == 0)


class BackupConversation(Conversation):
    user_id: str


class BackupChatTurn(Contract):
    id: str
    conversation_id: str
    sequence: int
    request_id: str
    selected_ids: list[str]
    # Left out when unrecorded, so turns stored before schema 19 keep their archived form.
    retrieved_evidence_ids: list[str] | None = Field(
        default=None, exclude_if=lambda ids: ids is None
    )
    # Left out when absent, so turns that edit or rerun nothing keep their archived form.
    source_turn_id: str | None = Field(default=None, max_length=36, exclude_if=lambda v: v is None)
    source_relation: TurnRelation | None = Field(default=None, exclude_if=lambda v: v is None)
    asked_from: AskedFrom | None = Field(default=None, exclude_if=lambda v: v is None)
    # Left out when the turn was asked from no view, so older turns keep their archived form.
    view_ids: list[str] | None = Field(default=None, exclude_if=lambda v: v is None)
