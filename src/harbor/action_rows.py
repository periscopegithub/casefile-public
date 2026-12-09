from datetime import datetime

from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class ActionTypeVersionRow(Base):
    __tablename__ = "action_type_versions"
    __table_args__ = (UniqueConstraint("request_id"),)
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    request_id: Mapped[str] = mapped_column(String(80))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ActionTypeStateRow(Base):
    __tablename__ = "action_type_states"
    __table_args__ = (
        ForeignKeyConstraint(
            ["id", "active_version"],
            ["action_type_versions.id", "action_type_versions.version"],
            ondelete="CASCADE",
        ),
    )
    id: Mapped[str] = mapped_column(String(60), primary_key=True)
    active_version: Mapped[int | None] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, default=0)


class ActionTypeActivationRow(Base):
    __tablename__ = "action_type_activations"
    __table_args__ = (UniqueConstraint("request_id"),)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    action_type_id: Mapped[str] = mapped_column(String(60))
    request_id: Mapped[str] = mapped_column(String(80))
    version: Mapped[int | None] = mapped_column(Integer)
    previous_version: Mapped[int | None] = mapped_column(Integer)
    actor: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


REFUSE_CHANGE = """
CREATE OR REPLACE FUNCTION refuse_action_type_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Action type history is immutable'
        USING ERRCODE = 'integrity_constraint_violation',
              TABLE = TG_TABLE_NAME,
              DETAIL = format('%s refused', TG_OP);
END
$$
"""
GUARDED = ("action_type_versions", "action_type_activations")
