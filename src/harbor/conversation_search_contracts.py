from typing import Literal, TypeAlias

from pydantic import Field

from harbor.chat_contracts import Conversation
from harbor.schemas import Contract

SearchStatus: TypeAlias = Literal["queued", "running", "completed", "failed", "cancelled"]


class ConversationSearchResult(Contract):
    conversation: Conversation
    snippet: str = Field(max_length=240)
    matched_field: Literal["title", "question", "answer"]
    turn_id: str | None = None
    status: SearchStatus | None = None
