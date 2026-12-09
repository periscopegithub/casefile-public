from datetime import datetime
from typing import Any, Literal

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base, now

SOURCE_CHECKS = (
    ("chat_turns_source_pair", "(source_turn_id IS NULL) = (source_relation IS NULL)"),
    ("chat_turns_source_relation", "source_relation IN ('edit','regenerate')"),
)


class ConversationRow(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(100), index=True)
    title: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ChatTurnRow(Base):
    __tablename__ = "chat_turns"
    __table_args__ = (
        ForeignKeyConstraint(["conversation_id"], ["conversations.id"], ondelete="CASCADE"),
        UniqueConstraint("conversation_id", "sequence"),
        UniqueConstraint("conversation_id", "request_id"),
        *(CheckConstraint(check, name=name) for name, check in SOURCE_CHECKS),
    )
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(String(80))
    sequence: Mapped[int] = mapped_column(Integer)
    request_id: Mapped[str] = mapped_column(String(36))
    selected_ids: Mapped[list[str]] = mapped_column(JSONB)
    retrieved_evidence_ids: Mapped[list[str] | None] = mapped_column(ARRAY(Text), default=None)
    # The earlier turn this one edits or reruns. No foreign key, so restore order does not
    # matter; backups check the pair instead (assistant_backup.validate).
    source_turn_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    source_relation: Mapped[Literal["edit", "regenerate"] | None] = mapped_column(
        String(12), nullable=True
    )
    asked_from: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True, default=None)
    # The view's object and link ids the asker could see at send time; the turn hides with them.
    view_ids: Mapped[list[str] | None] = mapped_column(ARRAY(Text), nullable=True, default=None)
