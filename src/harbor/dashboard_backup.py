from typing import TYPE_CHECKING

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.dashboard_contracts import Dashboard, DashboardVersion
from harbor.dashboard_resolution import validate_bar_reference
from harbor.dashboard_rows import DashboardRow, DashboardVersionRow
from harbor.import_backup import MaintenanceError
from harbor.schemas import Contract

if TYPE_CHECKING:
    from harbor.maintenance import Backup


class DashboardArchive(Contract):
    dashboards: list[Dashboard] = Field(default_factory=list)
    dashboard_versions: list[DashboardVersion] = Field(default_factory=list)


def validate_dashboard_format(archive: DashboardArchive, version: int) -> None:
    if version < 13 and (archive.dashboards or archive.dashboard_versions):
        raise MaintenanceError("Dashboard content requires backup format 13")


async def export_dashboards(session: AsyncSession) -> DashboardArchive:
    return DashboardArchive(
        dashboards=[
            Dashboard.model_validate_json(row.payload_json)
            for row in await session.scalars(select(DashboardRow).order_by(DashboardRow.id))
        ],
        dashboard_versions=[
            DashboardVersion.model_validate_json(row.payload_json)
            for row in await session.scalars(
                select(DashboardVersionRow).order_by(
                    DashboardVersionRow.dashboard_id,
                    DashboardVersionRow.version,
                )
            )
        ],
    )


async def restore_dashboards(session: AsyncSession, archive: DashboardArchive) -> None:
    for dashboard in archive.dashboards:
        first = next(
            item
            for item in archive.dashboard_versions
            if (item.dashboard_id, item.version) == (dashboard.id, 1)
        )
        session.add(
            DashboardRow(
                id=dashboard.id,
                request_id=str(first.request_id),
                payload_json=dashboard.model_dump_json(),
            )
        )
    for version in archive.dashboard_versions:
        session.add(
            DashboardVersionRow(
                dashboard_id=version.dashboard_id,
                version=version.version,
                request_id=str(version.request_id),
                payload_json=version.model_dump_json(),
            )
        )


def validate_dashboards(archive: "Backup") -> None:
    audit_events = {
        (event.actor, event.operation, event.target_id)
        for workspace in archive.workspaces
        for event in workspace.audit
        if event.outcome == "success"
    }
    catalog = {item.id: item for item in archive.dashboards}
    if len(catalog) != len(archive.dashboards) or (catalog and not archive.workspaces):
        raise MaintenanceError("Dashboard catalog has duplicate or unknown identities")
    versions = {(item.dashboard_id, item.version): item for item in archive.dashboard_versions}
    requests = {item.request_id for item in archive.dashboard_versions}
    if len(versions) != len(archive.dashboard_versions) or len(requests) != len(versions):
        raise MaintenanceError("Duplicate dashboard version or request identity")
    runs = {(item.run.summary_id, item.run.id): item.run for item in archive.summary_runs}
    for version in versions.values():
        key = version.dashboard_id
        expected = None if version.version == 1 else version.version - 1
        if key not in catalog or version.expected_version != expected:
            raise MaintenanceError("Dashboard version history is inconsistent")
        operation = "dashboard.created" if version.version == 1 else "dashboard.version.saved"
        if (
            version.created_by,
            operation,
            f"{version.dashboard_id}:{version.version}",
        ) not in audit_events:
            raise MaintenanceError("Dashboard history is missing its successful audit event")
        for panel in version.panels:
            if panel.kind != "graph_link":
                run = runs.get((panel.summary_id, panel.run_id))
                if run is None or run.status != "published":
                    raise MaintenanceError("Dashboard references an unavailable publication")
                if panel.kind == "summary_bar":
                    definition = next(
                        (
                            v
                            for v in archive.summary_versions
                            if (v.summary_id, v.version) == (run.summary_id, run.definition_version)
                        ),
                        None,
                    )
                    if definition is None:
                        raise MaintenanceError("Dashboard summary definition is unavailable")
                    try:
                        validate_bar_reference(panel, definition, run)
                    except ValueError as exc:
                        raise MaintenanceError("Dashboard chart selection is invalid") from exc
    for key, dashboard in catalog.items():
        history = sorted(
            (v for v in versions.values() if v.dashboard_id == key),
            key=lambda item: item.version,
        )
        if len(history) != dashboard.version or any(
            version.version != index for index, version in enumerate(history, start=1)
        ):
            raise MaintenanceError("Dashboard history contains gaps")
        first, last = history[0], history[-1]
        if (dashboard.title, dashboard.updated_at, dashboard.created_by, dashboard.created_at) != (
            last.title,
            last.created_at,
            first.created_by,
            first.created_at,
        ):
            raise MaintenanceError("Dashboard catalog does not match its immutable history")
