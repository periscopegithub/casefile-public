from typing import Literal

from pydantic import Field

from harbor.schemas import Contract

FeedTopic = Literal["records", "workspace", "jobs", "types", "actions", "triggers"]


class FeedCause(Contract):
    kind: str
    id: str | None = None


class FeedRecord(Contract):
    kind: Literal["object", "link", "assertion"]
    id: str
    operation: Literal["created", "updated", "deleted", "restored"]


class FeedEntry(Contract):
    at: str
    actor: str
    cause: FeedCause
    topics: list[FeedTopic]
    records: list[FeedRecord] = Field(default_factory=list)
    more_records: bool = False
    proposals: list[str] = Field(default_factory=list)
    jobs: list[str] = Field(default_factory=list)


class FeedPage(Contract):
    entries: list[FeedEntry]
    cursor: str
    more: bool = False


class FeedHistoryPage(Contract):
    entries: list[FeedEntry]
    older: str | None = None
