"""Persisted ordinary events must remain readable by base commit cb664ee6."""

import json

import pytest
from pydantic import Field
from sqlalchemy import select

from harbor.ai_events import (
    AdminEvent,
    AdminEventArchive,
    AdminEventRow,
    EventDetail,
    record,
    restore_events,
)
from harbor.config import Settings
from harbor.database import Database
from harbor.schemas import Contract


class BaseEventDetail(Contract):
    """The exact EventDetail field contract in cb664ee6 (extra fields forbidden)."""

    model: str | None = Field(default=None, max_length=200)
    previous_model: str | None = Field(default=None, max_length=200)
    effort: str | None = Field(default=None, max_length=40)
    previous_effort: str | None = Field(default=None, max_length=40)
    reason: str | None = Field(default=None, max_length=80)
    count: int | None = Field(default=None, ge=0)
    tokens: int | None = Field(default=None, ge=0)
    triggered_by: str | None = Field(default=None, max_length=100)


@pytest.mark.anyio
@pytest.mark.parametrize("restored", [False, True], ids=["new-event", "restored-event"])
async def test_ordinary_stored_event_is_readable_after_base_rollback(
    settings: Settings, restored: bool
) -> None:
    # Given an ordinary event with a zero count that must not be discarded.
    database = Database(settings)
    detail = EventDetail(model="fixture-model", count=0)
    try:
        # When the event is recorded or restored through the normal persistence path.
        if restored:
            archive = AdminEventArchive(
                ai_admin_events=[
                    AdminEvent(
                        id="rollback-fixture",
                        created_at="2026-10-10T00:00:00+00:00",
                        actor="fixture-admin",
                        action="model.changed",
                        outcome="success",
                        detail=detail,
                    )
                ]
            )
            async with database.sessions.begin() as session:
                await restore_events(session, archive)
        else:
            await record(database, "fixture-admin", "model.changed", detail=detail)
        # Then base code can read the stored bytes without accepting unknown keys.
        async with database.sessions() as session:
            stored = (await session.scalars(select(AdminEventRow))).one()
            base = BaseEventDetail.model_validate_json(stored.detail_json)
            assert base.model == "fixture-model" and base.count == 0
            assert not {"plugin_id", "enabled"} & json.loads(stored.detail_json).keys()
    finally:
        await database.close()
