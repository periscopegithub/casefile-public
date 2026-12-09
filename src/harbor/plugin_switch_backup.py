from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.import_backup import MaintenanceError
from harbor.plugin_switch_contracts import PluginSwitchState
from harbor.plugin_switch_rows import PluginSwitchRow
from harbor.schemas import Contract


class PluginSwitchArchive(Contract):
    plugin_switches: list[PluginSwitchState] = Field(default_factory=list)


async def export_switches(session: AsyncSession) -> list[PluginSwitchState]:
    rows = await session.scalars(select(PluginSwitchRow).order_by(PluginSwitchRow.scope))
    return [PluginSwitchState.model_validate_json(row.overrides_json) for row in rows]


def validate_switches(archive: PluginSwitchArchive, version: int) -> None:
    if version < 19 and archive.plugin_switches:
        raise MaintenanceError("Assistant plugin switches require backup format 19")
    if len({state.scope for state in archive.plugin_switches}) != len(archive.plugin_switches):
        raise MaintenanceError("Duplicate assistant plugin scope")


async def restore_switches(session: AsyncSession, archive: PluginSwitchArchive) -> None:
    for state in archive.plugin_switches:
        session.add(
            PluginSwitchRow(
                scope=state.scope, revision=state.revision, overrides_json=state.model_dump_json()
            )
        )
