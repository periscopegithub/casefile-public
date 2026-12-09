from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import uuid4

from pydantic import Field
from sqlalchemy import BigInteger, DateTime, Identity, String, Text, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapped, mapped_column

from harbor.database import Base, Database, now
from harbor.import_backup import MaintenanceError
from harbor.schemas import Contract

AdminAction = Literal[
    "connect.started",
    "connect.completed",
    "connect.failed",
    "model.changed",
    "effort.changed",
    "plugins.changed",
    "test.passed",
    "test.failed",
    "disconnect",
    "turns.stopped",
    "paused",
]


class AdminEventRow(Base):
    __tablename__ = "ai_admin_events"
    id: Mapped[str] = mapped_column(String(80), primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, Identity(), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    actor: Mapped[str] = mapped_column(String(100))
    action: Mapped[str] = mapped_column(String(40))
    outcome: Mapped[str] = mapped_column(String(20))
    detail_json: Mapped[str] = mapped_column(Text)


class EventDetail(Contract):
    plugin_id: str | None = Field(default=None, max_length=63)
    enabled: bool | None = None
    model: str | None = Field(default=None, max_length=200)
    previous_model: str | None = Field(default=None, max_length=200)
    effort: str | None = Field(default=None, max_length=40)
    previous_effort: str | None = Field(default=None, max_length=40)
    reason: str | None = Field(default=None, max_length=80)
    count: int | None = Field(default=None, ge=0)
    tokens: int | None = Field(default=None, ge=0)
    triggered_by: str | None = Field(default=None, max_length=100)


@dataclass(frozen=True)
class EventDraft:
    action: AdminAction
    detail: EventDetail | None = None
    outcome: Literal["success", "failure"] = "success"


class AdminEvent(Contract):
    id: str
    created_at: str
    actor: str = Field(max_length=100)
    action: AdminAction
    outcome: Literal["success", "failure"]
    detail: EventDetail


class AdminEventArchive(Contract):
    ai_admin_events: list[AdminEvent] = Field(default_factory=list)


def add_event(
    session: AsyncSession,
    actor: str,
    action: AdminAction,
    *,
    outcome: Literal["success", "failure"] = "success",
    detail: EventDetail | None = None,
) -> None:
    session.add(
        AdminEventRow(
            id=str(uuid4()),
            created_at=now(),
            actor=actor,
            action=action,
            outcome=outcome,
            detail_json=(detail or EventDetail()).model_dump_json(exclude_none=True),
        )
    )


async def record(
    database: Database,
    actor: str,
    action: AdminAction,
    *,
    outcome: Literal["success", "failure"] = "success",
    detail: EventDetail | None = None,
) -> None:
    async with database.sessions.begin() as session:
        add_event(session, actor, action, outcome=outcome, detail=detail)


def event_contract(row: AdminEventRow) -> AdminEvent:
    return AdminEvent.model_validate(
        {
            "id": row.id,
            "created_at": row.created_at.isoformat(),
            "actor": row.actor,
            "action": row.action,
            "outcome": row.outcome,
            "detail": EventDetail.model_validate_json(row.detail_json),
        }
    )


async def recent(database: Database, limit: int = 100) -> list[AdminEvent]:
    async with database.sessions() as session:
        rows = await session.scalars(
            select(AdminEventRow).order_by(AdminEventRow.sequence.desc()).limit(limit)
        )
        return [event_contract(row) for row in rows]


async def export_events(session: AsyncSession) -> list[AdminEvent]:
    rows = await session.scalars(select(AdminEventRow).order_by(AdminEventRow.sequence))
    return [event_contract(row) for row in rows]


def validate_events(archive: AdminEventArchive, version: int) -> None:
    if version < 19 and any(event.action == "plugins.changed" for event in archive.ai_admin_events):
        raise MaintenanceError("Assistant plugin activity requires backup format 19")
    if version < 17 and archive.ai_admin_events:
        raise MaintenanceError("Organisation AI activity requires backup format 17")
    if len({event.id for event in archive.ai_admin_events}) != len(archive.ai_admin_events):
        raise MaintenanceError("Duplicate Organisation AI activity entry")


async def restore_events(session: AsyncSession, archive: AdminEventArchive) -> None:
    for event in archive.ai_admin_events:
        session.add(
            AdminEventRow(
                id=event.id,
                created_at=datetime.fromisoformat(event.created_at),
                actor=event.actor,
                action=event.action,
                outcome=event.outcome,
                detail_json=event.detail.model_dump_json(exclude_none=True),
            )
        )
        await session.flush()
