import anyio
from fastapi import HTTPException
from pydantic import JsonValue
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.ai_events import EventDetail, add_event
from harbor.assistant.composition import (
    composed,
    effective_assistant,
    switch_choices,
    switch_lock,
    switch_state,
)
from harbor.assistant.runtime import assistant_for
from harbor.config import Settings
from harbor.database import JobRow
from harbor.organisation_ai import active_questions
from harbor.plugin_switch_contracts import (
    PluginChoice,
    PluginControls,
    PluginSwitchState,
    SwitchPlugin,
)
from harbor.plugin_switch_rows import PluginSwitchRow
from harbor.plugins import PluginError


async def has_dormant_switches(session: AsyncSession, scope: str) -> bool:
    rows = await session.stream_scalars(
        select(PluginSwitchRow.overrides_json)
        .where(PluginSwitchRow.scope != scope)
        .execution_options(yield_per=200)
    )
    try:
        async for payload in rows:
            if PluginSwitchState.model_validate_json(payload).overrides:
                return True
        return False
    finally:
        await rows.close()


async def describe_plugins(session: AsyncSession, settings: Settings) -> dict[str, JsonValue]:
    baseline = assistant_for(settings)
    state = await switch_state(session, baseline)
    assistant = await effective_assistant(session, settings)
    count_rows = await session.execute(
        select(JobRow.status, func.count())
        .where(JobRow.id.in_(active_questions().with_only_columns(JobRow.id)))
        .group_by(JobRow.status)
    )
    counts = {status: count for status, count in count_rows.tuples()}
    controls = PluginControls(
        scope=state.scope,
        revision=state.revision,
        choices=tuple(
            PluginChoice(id=choice.id, enabled=state.overrides.get(choice.id, choice.enabled))
            for choice in await anyio.to_thread.run_sync(switch_choices, baseline, settings)
        ),
        queued=counts.get("queued", 0),
        running=counts.get("running", 0),
        saved_switches_out_of_scope=await has_dormant_switches(session, state.scope),
    )
    description = assistant.describe()
    description["controls"] = controls.model_dump(mode="json")
    return description


async def switch_plugin(session: AsyncSession, settings: Settings, change: SwitchPlugin) -> bool:
    await switch_lock(session, exclusive=True)
    baseline = assistant_for(settings)
    state = await switch_state(session, baseline)
    if (change.expected_scope, change.expected_revision) != (state.scope, state.revision):
        raise HTTPException(409, "Assistant plugins changed; refresh before switching")
    eligible = {
        choice.id: choice.enabled
        for choice in await anyio.to_thread.run_sync(switch_choices, baseline, settings)
    }
    if change.id not in eligible:
        raise HTTPException(422, "Only optional profile tools and context plugins can be switched")
    if state.overrides.get(change.id, eligible[change.id]) == change.enabled:
        return False
    overrides = dict(state.overrides)
    if change.enabled == eligible[change.id]:
        overrides.pop(change.id, None)
    else:
        overrides[change.id] = change.enabled
    updated = state.model_copy(update={"revision": state.revision + 1, "overrides": overrides})
    try:
        composed(
            baseline,
            updated.model_copy(
                update={
                    "overrides": {key: value for key, value in overrides.items() if key in eligible}
                }
            ),
        )
    except PluginError:
        raise HTTPException(422, "This plugin combination cannot be composed") from None
    await session.merge(
        PluginSwitchRow(
            scope=updated.scope, revision=updated.revision, overrides_json=updated.model_dump_json()
        )
    )
    await session.flush()
    return True


def record_switch(session: AsyncSession, actor: str, change: SwitchPlugin) -> None:
    add_event(
        session,
        actor,
        "plugins.changed",
        detail=EventDetail(
            plugin_id=change.id,
            enabled=change.enabled,
        ),
    )
