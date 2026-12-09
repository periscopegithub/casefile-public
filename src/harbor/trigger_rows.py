from datetime import datetime

from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    DateTime,
    Identity,
    Index,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class TriggerVersionRow(Base):
    __tablename__ = "trigger_versions"
    __table_args__ = (UniqueConstraint("request_id"),)
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TriggerStateRow(Base):
    __tablename__ = "trigger_states"
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    active_version: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="inactive")
    paused_reason: Mapped[str | None] = mapped_column(String(30))
    activated_by: Mapped[str | None] = mapped_column(String(200))
    revision: Mapped[int] = mapped_column(Integer, default=0)
    cursor_seq: Mapped[int] = mapped_column(BigInteger, default=0)
    epoch: Mapped[str] = mapped_column(String(36), default="")
    readable_sources: Mapped[list[str]] = mapped_column(JSONB, default=list)
    hour_started: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    fired_in_hour: Mapped[int] = mapped_column(Integer, default=0)
    refused_in_row: Mapped[int] = mapped_column(Integer, default=0)


class TriggerActivationRow(Base):
    __tablename__ = "trigger_activations"
    __table_args__ = (UniqueConstraint("request_id"),)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    trigger_id: Mapped[str] = mapped_column(String(60))
    request_id: Mapped[str] = mapped_column(String(80))
    version: Mapped[int | None] = mapped_column(Integer)
    previous_version: Mapped[int | None] = mapped_column(Integer)
    actor: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TriggerMemberRow(Base):
    __tablename__ = "trigger_members"
    trigger_id: Mapped[str] = mapped_column(String(60), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(80), primary_key=True)


class TriggerFiringRow(Base):
    __tablename__ = "trigger_firings"
    __table_args__ = (
        UniqueConstraint("dedupe_key"),
        Index("trigger_firings_recent", "trigger_id", "at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    trigger_id: Mapped[str] = mapped_column(String(60))
    version: Mapped[int] = mapped_column(Integer)
    dedupe_key: Mapped[str] = mapped_column(String(300))
    change_seq: Mapped[int] = mapped_column(BigInteger)
    object_id: Mapped[str | None] = mapped_column(String(80))
    link_id: Mapped[str | None] = mapped_column(String(80))
    outcome: Mapped[str] = mapped_column(String(20))
    detail: Mapped[str] = mapped_column(String(200), default="")
    proposal_id: Mapped[str | None] = mapped_column(String(80))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # The activator's readable sources the condition read, sorted; NULL before Task 15 (D-14).
    read_sources: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)


REFUSE_CHANGE = """
CREATE OR REPLACE FUNCTION refuse_trigger_history_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Trigger history is immutable'
        USING ERRCODE = 'integrity_constraint_violation',
              TABLE = TG_TABLE_NAME,
              DETAIL = format('%s refused', TG_OP);
END
$$
"""
GUARDED = ("trigger_versions", "trigger_activations")
