from datetime import datetime
from typing import Any, Final

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Sequence,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base
from harbor.org_rules import STAFF_ID_PATTERN, TEAM_FIELDS

# Every Team but the root takes its number from here; the root is always the literal T0001.
TEAM_NUMBER: Final = Sequence("team_number_seq", metadata=Base.metadata, start=1)
EVENT_KINDS: Final = (
    "team.created",
    "team.updated",
    "team.removed",
    "user.created",
    "user.updated",
    "access.changed",
    "source.registered",
)


class TeamRow(Base):
    __tablename__ = "teams"
    __table_args__ = (
        CheckConstraint(r"id ~ '^T[0-9]{4,}$'", name="teams_id_form"),
        CheckConstraint(
            "function IN ('read', 'read_approve', 'global_approver')", name="teams_function"
        ),
        *(
            CheckConstraint(
                f"{field} = btrim({field}) AND char_length({field}) BETWEEN 1 AND 80",
                name=f"teams_{field}_trimmed",
            )
            for field in TEAM_FIELDS
        ),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="teams_not_own_parent"),
        CheckConstraint("version >= 1 AND access_version >= 1", name="teams_versions"),
        # One root ever, and it is never removed: together, one active root.
        CheckConstraint("parent_id IS NOT NULL OR removed_at IS NULL", name="teams_root_active"),
        Index(
            "teams_one_root",
            text("(parent_id IS NULL)"),
            unique=True,
            postgresql_where=text("parent_id IS NULL"),
        ),
        Index("teams_parent", "parent_id"),
    )
    id: Mapped[str] = mapped_column(String(20), primary_key=True)
    parent_id: Mapped[str | None] = mapped_column(String(20), ForeignKey("teams.id"))
    department: Mapped[str] = mapped_column(String(80))
    market: Mapped[str] = mapped_column(String(80))
    region: Mapped[str] = mapped_column(String(80))
    function: Mapped[str] = mapped_column(String(20))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    access_version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DataSourceRow(Base):
    __tablename__ = "data_sources"
    __table_args__ = (
        CheckConstraint("kind IN ('team', 'seed')", name="data_sources_kind"),
        CheckConstraint(
            "(kind = 'team' AND team_id = id) OR (kind = 'seed' AND team_id IS NULL "
            "AND id ~ '^seed-[a-z0-9]+(-[a-z0-9]+)*$')",
            name="data_sources_shape",
        ),
        CheckConstraint(
            "label = btrim(label) AND char_length(label) BETWEEN 1 AND 300",
            name="data_sources_label",
        ),
    )
    id: Mapped[str] = mapped_column(String(100), primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))
    label: Mapped[str] = mapped_column(Text)
    team_id: Mapped[str | None] = mapped_column(String(20), ForeignKey("teams.id"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TeamSourceAccessRow(Base):
    __tablename__ = "team_source_access"
    __table_args__ = (
        CheckConstraint("team_id <> source_id", name="team_source_access_not_own"),
        Index("team_source_access_source", "source_id"),
    )
    team_id: Mapped[str] = mapped_column(String(20), ForeignKey("teams.id"), primary_key=True)
    source_id: Mapped[str] = mapped_column(
        String(100), ForeignKey("data_sources.id"), primary_key=True
    )


class UserRow(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(f"staff_id ~ '{STAFF_ID_PATTERN}'", name="users_staff_id_form"),
        CheckConstraint(
            "display_name = btrim(display_name) AND char_length(display_name) BETWEEN 1 AND 120",
            name="users_display_name",
        ),
        CheckConstraint(
            "sign_in_email IS NULL OR (sign_in_email = lower(btrim(sign_in_email)) "
            "AND char_length(sign_in_email) BETWEEN 3 AND 254 "
            "AND position('@' in sign_in_email) > 1)",
            name="users_sign_in_email",
        ),
        CheckConstraint("version >= 1", name="users_version"),
        Index("users_staff_id_upper", text("upper(staff_id)"), unique=True),
        Index("users_team", "team_id"),
    )
    staff_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(120))
    sign_in_email: Mapped[str | None] = mapped_column(String(254), unique=True)
    team_id: Mapped[str | None] = mapped_column(String(20), ForeignKey("teams.id"))
    is_admin: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OrgEventRow(Base):
    __tablename__ = "admin_events"
    __table_args__ = (
        CheckConstraint(
            f"kind IN ({', '.join(repr(kind) for kind in EVENT_KINDS)})",
            name="admin_events_kind",
        ),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    actor: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(40))
    target: Mapped[str] = mapped_column(String(100))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))


REFUSE_CHANGE = """
CREATE OR REPLACE FUNCTION refuse_admin_event_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'Admin events are append-only'
        USING ERRCODE = 'integrity_constraint_violation',
              TABLE = TG_TABLE_NAME,
              DETAIL = format('%s refused', TG_OP);
END
$$
"""
GUARDED = ("admin_events",)
