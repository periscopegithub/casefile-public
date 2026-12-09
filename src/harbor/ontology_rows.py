from datetime import date, datetime
from typing import Final

from pydantic import JsonValue
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base


class ObjectTypeRow(Base):
    __tablename__ = "ontology_object_types"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class LinkTypeRow(Base):
    __tablename__ = "ontology_link_types"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)


class ObjectRow(Base):
    __tablename__ = "ontology_objects"
    __table_args__ = (
        ForeignKeyConstraint(
            ["type_id", "type_version"],
            ["ontology_object_types.id", "ontology_object_types.version"],
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(["name_source_id"], ["data_sources.id"]),
        ForeignKeyConstraint(["description_source_id"], ["data_sources.id"]),
        CheckConstraint(
            "(description_source_id IS NULL) = (COALESCE(payload ->> 'description', '') = '')",
            name="ontology_objects_description_sourced",
        ),
        Index("ontology_objects_type", "type_id"),
        Index("ontology_objects_name_id", "name", "id"),
        Index(
            "ontology_objects_properties",
            text("(payload -> 'properties') jsonb_path_ops"),
            postgresql_using="gin",
        ),
        Index("ontology_objects_name_source", "name_source_id"),
        Index("ontology_objects_description_source", "description_source_id"),
    )
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    type_id: Mapped[str] = mapped_column(String(80))
    type_version: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(500), index=True)
    version: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    name_source_id: Mapped[str] = mapped_column(String(100))
    property_sources: Mapped[dict[str, str]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    # NULL exactly when the object has no description: a foreign key cannot hold "".
    description_source_id: Mapped[str | None] = mapped_column(String(100))


class AssertionRow(Base):
    __tablename__ = "ontology_assertions"
    __table_args__ = (
        ForeignKeyConstraint(["object_id"], ["ontology_objects.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["evidence_id"], ["evidence.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["data_source_id"], ["data_sources.id"]),
        Index("ontology_assertions_values", "object_id", "property_name"),
        Index("ontology_assertions_source", "data_source_id"),
        Index(
            "ontology_assertions_one_pin",
            "object_id",
            "property_name",
            unique=True,
            postgresql_where=text("pinned"),
        ),
    )
    id: Mapped[str] = mapped_column(String(240), primary_key=True)
    object_id: Mapped[str] = mapped_column(String(80), index=True)
    evidence_id: Mapped[str | None] = mapped_column(String(80))
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    property_name: Mapped[str] = mapped_column(String(80))
    data_source_id: Mapped[str] = mapped_column(String(100))
    source_date: Mapped[date | None] = mapped_column(Date)
    security_level: Mapped[int | None] = mapped_column(SmallInteger)
    reference: Mapped[str | None] = mapped_column(Text)
    pinned: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LinkRow(Base):
    __tablename__ = "ontology_links"
    __table_args__ = (
        ForeignKeyConstraint(["source_id"], ["ontology_objects.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(["target_id"], ["ontology_objects.id"], ondelete="CASCADE"),
        ForeignKeyConstraint(
            ["type_id", "type_version"],
            ["ontology_link_types.id", "ontology_link_types.version"],
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(["data_source_id"], ["data_sources.id"]),
        Index("ontology_links_type", "type_id"),
        Index("ontology_links_source", "data_source_id"),
    )
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    # The link's source endpoint; the data source it comes from is data_source_id.
    source_id: Mapped[str] = mapped_column(String(80), index=True)
    target_id: Mapped[str] = mapped_column(String(80), index=True)
    type_id: Mapped[str] = mapped_column(String(80))
    type_version: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer)
    payload: Mapped[dict[str, JsonValue]] = mapped_column(JSONB)
    data_source_id: Mapped[str] = mapped_column(String(100))


class RecordVersionRow(Base):
    __tablename__ = "ontology_record_versions"
    __table_args__ = (
        CheckConstraint("kind IN ('object', 'link', 'assertion')"),
        CheckConstraint("operation IN ('created', 'updated', 'deleted', 'restored')"),
        CheckConstraint("(operation = 'deleted') = (payload IS NULL)"),
        Index("ontology_record_versions_record", "kind", "record_id"),
        Index("ontology_record_versions_recorded", "recorded_at"),
        Index("ontology_record_versions_change", "change_seq"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    kind: Mapped[str] = mapped_column(String(20))
    record_id: Mapped[str] = mapped_column(String(80))
    version: Mapped[int] = mapped_column(Integer)
    operation: Mapped[str] = mapped_column(String(20))
    payload: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB(none_as_null=True))
    actor: Mapped[str] = mapped_column(String(200))
    cause_kind: Mapped[str] = mapped_column(String(40))
    cause_id: Mapped[str] = mapped_column(String(200))
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    change_seq: Mapped[int | None] = mapped_column(BigInteger)


CHECK_PROPERTY_SOURCES: Final = """
CREATE OR REPLACE FUNCTION harbor_check_property_sources() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF ARRAY(SELECT jsonb_object_keys(NEW.payload -> 'properties') ORDER BY 1)
        IS DISTINCT FROM ARRAY(SELECT jsonb_object_keys(NEW.property_sources) ORDER BY 1) THEN
        RAISE EXCEPTION 'Property sources must name exactly the object''s properties'
            USING ERRCODE = 'check_violation', TABLE = TG_TABLE_NAME;
    END IF;
    IF EXISTS (SELECT 1 FROM jsonb_each_text(NEW.property_sources) AS s(key, value)
               WHERE NOT EXISTS (SELECT 1 FROM data_sources d WHERE d.id = s.value)) THEN
        RAISE EXCEPTION 'Property sources must name registered data sources'
            USING ERRCODE = 'foreign_key_violation', TABLE = TG_TABLE_NAME;
    END IF;
    RETURN NEW;
END
$$
"""
PROPERTY_SOURCES_TRIGGER: Final = (
    "CREATE OR REPLACE TRIGGER ontology_objects_property_sources BEFORE INSERT OR UPDATE "
    "ON ontology_objects FOR EACH ROW EXECUTE FUNCTION harbor_check_property_sources()"
)
