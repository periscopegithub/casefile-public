from datetime import UTC, datetime
from typing import Final

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    column,
    select,
    table,
    text,
)
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from harbor.config import Settings

WORKSPACE_ID: Final = 1
MARKER_VERSIONS: Final = frozenset({1})
CASEFILE_DATA: Final = (
    "This database schema holds Casefile data. Ontograph needs its own database: see README, Setup."
)
UNKNOWN_TABLES: Final = (
    "This database schema holds tables Ontograph didn't create: see README, Setup."
)
EARLIER_BUILD: Final = (
    "This schema was created by an earlier overhaul build; drop it and run harbor init again."
)
# Baseline 1 changes in place, so a version 1 schema holding a table that a later baseline
# dropped was made by an earlier build.
RETIRED_TABLES: Final = frozenset(
    {
        "memberships",
        "markings",
        "marking_clearances",
        "evidence_marks",
        "upload_marks",
        "import_marks",
    }
)
# Relations of every kind: CREATE TABLE IF NOT EXISTS skips a name that any relation holds, and
# create_all takes a view or a foreign table for the table it was about to create.
SCHEMA_RELATIONS: Final = (
    "SELECT c.relname FROM pg_catalog.pg_class c "
    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :schema"
)
# The marker as initialize makes it: an ordinary table keyed by its integer version column.
SOUND_MARKER: Final = (
    "SELECT EXISTS (SELECT FROM pg_catalog.pg_class c "
    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    "JOIN pg_catalog.pg_index i ON i.indrelid = c.oid AND i.indisprimary AND i.indnatts = 1 "
    "JOIN pg_catalog.pg_attribute a ON a.attrelid = c.oid AND a.attnum = i.indkey[0] "
    "WHERE n.nspname = :schema AND c.relname = 'ontograph_schema' AND c.relkind = 'r' "
    "AND a.attname = 'version' AND a.atttypid = 'pg_catalog.int4'::pg_catalog.regtype)"
)


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class WorkspaceMetaRow(Base):
    __tablename__ = "workspace_meta"
    __table_args__ = (CheckConstraint("id = 1", name="workspace_meta_singleton"),)
    id: Mapped[int] = mapped_column(
        SmallInteger, primary_key=True, autoincrement=False, server_default=text("1")
    )
    title: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, server_default="")
    synthetic: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    version: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    workspace_json: Mapped[str] = mapped_column(Text)


class EvidenceRow(Base):
    __tablename__ = "evidence"
    __table_args__ = (
        ForeignKeyConstraint(["data_source_id"], ["data_sources.id"]),
        Index("evidence_search", text("to_tsvector('english', content)"), postgresql_using="gin"),
        Index("evidence_source", "data_source_id"),
    )
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    content: Mapped[str] = mapped_column(Text)
    payload_json: Mapped[str] = mapped_column(Text)
    data_source_id: Mapped[str] = mapped_column(String(100))


class JobRow(Base):
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("deduplication_key"),)
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    payload_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[str] = mapped_column(String(80), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    deduplication_key: Mapped[str | None] = mapped_column(String(100))


class UsageRow(Base):
    __tablename__ = "model_usage"
    day: Mapped[str] = mapped_column(String(10), primary_key=True)
    calls: Mapped[int] = mapped_column(Integer, default=0)


async def lock_workspace(session: AsyncSession) -> None:
    """Take the workspace row before any other row lock; a missing row locks nothing."""
    await session.execute(
        select(WorkspaceMetaRow.id).where(WorkspaceMetaRow.id == WORKSPACE_ID).with_for_update()
    )


class ForeignSchema(RuntimeError):
    pass


async def refuse_foreign_schema(connection: AsyncConnection, schema: str) -> None:
    """Runs before any DDL and only reads; a missing schema counts as empty."""
    names = set(await connection.scalars(text(SCHEMA_RELATIONS), {"schema": schema}))
    if not names:
        return
    if "ontograph_schema" not in names:
        casefile = names & {"cases", "schema_versions"}
        raise ForeignSchema(CASEFILE_DATA if casefile else UNKNOWN_TABLES)
    if await connection.scalar(text(SOUND_MARKER), {"schema": schema}):
        marker = table("ontograph_schema", column("version"), schema=schema)
        versions = set(await connection.scalars(select(marker.c.version)))
        if versions and versions <= MARKER_VERSIONS:
            if names & RETIRED_TABLES:
                raise ForeignSchema(EARLIER_BUILD)
            return
        if 0 in versions:
            raise ForeignSchema(EARLIER_BUILD)
    raise ForeignSchema(UNKNOWN_TABLES)


class Database:
    def __init__(self, settings: Settings):
        self.schema = settings.database_schema
        self.engine = create_async_engine(
            settings.database_url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            connect_args={"server_settings": {"search_path": settings.database_schema}},
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def initialize(self) -> None:
        from harbor.schema_baseline import apply_baseline

        async with self.engine.begin() as connection:
            await connection.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(current_schema()))")
            )
            await refuse_foreign_schema(connection, self.schema)
            await connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            await apply_baseline(connection)

    async def verify_schema(self) -> None:
        async with self.engine.connect() as connection:
            await refuse_foreign_schema(connection, self.schema)

    async def close(self) -> None:
        await self.engine.dispose()


SessionFactory = async_sessionmaker[AsyncSession]
