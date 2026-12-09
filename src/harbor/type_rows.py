from datetime import datetime

from pydantic import JsonValue
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base

TYPE_KINDS = ("object", "link", "value", "interface")
STATUSES = ("experimental", "active", "deprecated")
RULES = ("kind", "enum", "pattern", "range", "length", "pair", "cardinality")


def one_of(column: str, values: tuple[str, ...]) -> CheckConstraint:
    listed = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({listed})", name=f"{column}_allowed")


class ValueTypeRow(Base):
    __tablename__ = "ontology_value_types"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class InterfaceRow(Base):
    __tablename__ = "ontology_interfaces"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


# Status lives beside the immutable versions so that a status change is not a new version.
class TypeStateRow(Base):
    __tablename__ = "ontology_type_states"
    __table_args__ = (
        one_of("type_kind", TYPE_KINDS),
        one_of("status", STATUSES),
    )
    type_kind: Mapped[str] = mapped_column(String(20), primary_key=True)
    type_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    status: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int] = mapped_column(Integer, default=0)
    updated_by: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Derived from records and their type definitions; rebuilt, never archived.
class ViolationRow(Base):
    __tablename__ = "ontology_violations"
    __table_args__ = (
        one_of("record_kind", ("object", "link")),
        one_of("rule", RULES),
        Index("ontology_violations_record", "record_kind", "record_id"),
    )
    record_kind: Mapped[str] = mapped_column(String(10), primary_key=True)
    record_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    property: Mapped[str] = mapped_column(String(200), primary_key=True)
    rule: Mapped[str] = mapped_column(String(20), primary_key=True)
    detail: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


GUARDED = ("ontology_value_types", "ontology_interfaces")
