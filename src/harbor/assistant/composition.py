import inspect
import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import anyio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.assistant.plugin_eligibility import PluginEligibilityUnavailable, eligible_sources
from harbor.assistant.runtime import CATALOG, Assistant, assistant_for
from harbor.assistant.seams import RESERVED
from harbor.config import Settings
from harbor.plugin_switch_contracts import PluginChoice, PluginSwitchState
from harbor.plugin_switch_rows import PluginSwitchRow
from harbor.plugins import Context, mount


def baseline_scope(assistant: Assistant) -> str:
    identity = {
        "name": assistant.profile.name,
        "description": assistant.profile.description,
        "fingerprint": assistant.fingerprint,
        "rows": [
            [
                row.id,
                row.plugin,
                dict(row.config),
                row.disabled,
                plugin.name,
                plugin.version,
                plugin.role,
                plugin.mandatory,
            ]
            for row in assistant.profile.rows
            if (plugin := CATALOG.resolve(row.plugin, row.origin))
        ],
    }
    return sha256(json.dumps(identity, sort_keys=True, default=str).encode()).hexdigest()


def switch_choices(assistant: Assistant, settings: Settings) -> tuple[PluginChoice, ...]:
    choices: list[PluginChoice] = []
    sources: dict[str, Path] = {}
    for row in assistant.profile.rows:
        plugin = CATALOG.resolve(row.plugin, row.origin)
        if plugin.mandatory or plugin.role not in {"tool", "context"}:
            continue
        if settings.preproduction_enabled:
            source = inspect.getsourcefile(plugin.apply)
            if source is None:
                raise PluginEligibilityUnavailable()
            sources[row.id] = Path(source)
        choices.append(PluginChoice(id=row.id, enabled=not row.disabled))
    if settings.preproduction_enabled:
        eligible = eligible_sources(settings, tuple(sources.values()))
        return tuple(choice for choice in choices if sources[choice.id] in eligible)
    return tuple(choices)


def composed(assistant: Assistant, state: PluginSwitchState) -> Assistant:
    if not state.overrides:
        return assistant
    profile = replace(
        assistant.profile,
        rows=tuple(
            replace(row, disabled=not state.overrides[row.id]) if row.id in state.overrides else row
            for row in assistant.profile.rows
        ),
    )
    ctx = Context(reserved=RESERVED)
    return Assistant(ctx, profile, mount(ctx, profile, CATALOG))


async def switch_lock(session: AsyncSession, *, exclusive: bool = False) -> None:
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    await session.execute(
        text(
            f"SELECT {function}(hashtext(current_schema()), hashtext('assistant-plugin-switches'))"
        )
    )


async def switch_state(session: AsyncSession, baseline: Assistant) -> PluginSwitchState:
    scope = baseline_scope(baseline)
    row = await session.get(PluginSwitchRow, scope, populate_existing=True)
    if row is None:
        return PluginSwitchState(scope=scope)
    return PluginSwitchState.model_validate_json(row.overrides_json)


async def effective_assistant(session: AsyncSession, settings: Settings) -> Assistant:
    baseline = assistant_for(settings)
    state = await switch_state(session, baseline)
    eligible = {
        choice.id for choice in await anyio.to_thread.run_sync(switch_choices, baseline, settings)
    }
    state = state.model_copy(
        update={
            "overrides": {key: value for key, value in state.overrides.items() if key in eligible}
        }
    )
    return composed(baseline, state)
