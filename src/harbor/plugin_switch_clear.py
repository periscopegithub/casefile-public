from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.ai_events import EventDetail, add_event
from harbor.assistant.composition import switch_lock, switch_state
from harbor.assistant.runtime import assistant_for
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.plugin_switch_contracts import ClearOldSwitches
from harbor.plugin_switch_rows import PluginSwitchRow
from harbor.plugin_switches import describe_plugins


async def clear_old_switches(
    session: AsyncSession, settings: Settings, change: ClearOldSwitches
) -> int:
    """Serialize cleanup with switches; preserve the current scope's overrides."""
    await switch_lock(session, exclusive=True)
    state = await switch_state(session, assistant_for(settings))
    if (change.expected_scope, change.expected_revision) != (state.scope, state.revision):
        raise HTTPException(409, "Assistant plugins changed; refresh before clearing old switches")
    rows = await session.scalars(
        select(PluginSwitchRow).where(PluginSwitchRow.scope != state.scope).with_for_update()
    )
    old_rows = list(rows)
    if not old_rows:
        return 0
    for row in old_rows:
        await session.delete(row)
    updated = state.model_copy(update={"revision": state.revision + 1})
    await session.merge(
        PluginSwitchRow(
            scope=updated.scope, revision=updated.revision, overrides_json=updated.model_dump_json()
        )
    )
    await session.flush()
    return len(old_rows)


def clear_switch_router(
    database: Database, settings: Settings, admin: Callable[..., Awaitable[Identity]]
) -> APIRouter:
    router = APIRouter()

    @router.post("/plugins/clear-old")
    async def clear(
        payload: ClearOldSwitches, user: Annotated[Identity, Depends(admin)]
    ) -> dict[str, JsonValue]:
        async with database.sessions.begin() as session:
            count = await clear_old_switches(session, settings, payload)
            if count:
                add_event(
                    session,
                    user.id,
                    "plugins.changed",
                    detail=EventDetail(reason="old_switches_cleared", count=count),
                )
            return await describe_plugins(session, settings)

    return router
