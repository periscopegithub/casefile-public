from typing import assert_never
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from harbor import approval
from harbor.dashboard_contracts import (
    CreateDashboard,
    Dashboard,
    DashboardVersion,
    SaveDashboardVersion,
)
from harbor.dashboard_resolution import validate_panels
from harbor.dashboard_rows import DashboardRow, DashboardVersionRow
from harbor.database import now
from harbor.dataset_records import IngestionSession, record_ingestion_event
from harbor.ontology_writes import ROOT_SOURCE


def dashboard_visible(scope: IngestionSession, dashboard: Dashboard) -> bool:
    return scope.visibility.reads(dashboard.data_source_id or ROOT_SOURCE)


def author_source(scope: IngestionSession) -> str:
    team = approval.require_proposer(scope.user).team
    return team.id if team is not None else ROOT_SOURCE


async def get_dashboard(scope: IngestionSession, dashboard_id: str) -> DashboardRow:
    """The dashboard's row; one whose author's Team the reader can't read is unknown (D-13)."""
    row = await scope.session.get(DashboardRow, dashboard_id)
    if row is None or not dashboard_visible(scope, Dashboard.model_validate_json(row.payload_json)):
        raise HTTPException(404, "Dashboard not found")
    return row


async def get_version(scope: IngestionSession, dashboard_id: str, version: int) -> DashboardVersion:
    await get_dashboard(scope, dashboard_id)
    row = await scope.session.get(DashboardVersionRow, (dashboard_id, version))
    if row is None:
        raise HTTPException(404, "Dashboard version not found")
    value = DashboardVersion.model_validate_json(row.payload_json)
    if (value.dashboard_id, value.version, str(value.request_id)) != (
        row.dashboard_id,
        row.version,
        row.request_id,
    ):
        raise HTTPException(409, "Dashboard version integrity mismatch")
    return value


async def save_dashboard(
    scope: IngestionSession,
    dashboard_id: str | None,
    request: CreateDashboard | SaveDashboardVersion,
) -> DashboardVersion:
    prior = await scope.session.scalar(
        select(DashboardVersionRow).where(
            DashboardVersionRow.request_id == str(request.request_id),
        )
    )
    match request:
        case SaveDashboardVersion():
            expected = request.expected_version
        case CreateDashboard():
            expected = None
        case unreachable:
            assert_never(unreachable)
    if prior is not None:
        value = await get_version(scope, prior.dashboard_id, prior.version)
        if (
            value.created_by != scope.user.id
            or value.title != request.title
            or value.panels != request.panels
            or value.expected_version != expected
            or (dashboard_id is not None and value.dashboard_id != dashboard_id)
            or (dashboard_id is None and value.version != 1)
        ):
            raise HTTPException(409, "Request ID already used for another dashboard request")
        return value
    catalog_row = await get_dashboard(scope, dashboard_id) if dashboard_id is not None else None
    original = Dashboard.model_validate_json(catalog_row.payload_json) if catalog_row else None
    if original is not None and original.created_by.casefold() != scope.user.id.casefold():
        raise HTTPException(403, "Only the dashboard's author can save a new version.")
    if original is not None and original.version != expected:
        raise HTTPException(409, "Dashboard changed; reload before saving")
    await validate_panels(scope, request.panels)
    timestamp = now().isoformat()
    value = DashboardVersion(
        **request.model_dump(exclude={"expected_version"}),
        dashboard_id=dashboard_id or str(uuid4()),
        version=original.version + 1 if original else 1,
        expected_version=expected,
        created_by=scope.user.id,
        created_at=timestamp,
    )
    catalog = Dashboard(
        id=value.dashboard_id,
        title=value.title,
        version=value.version,
        created_by=original.created_by if original else scope.user.id,
        created_at=original.created_at if original else timestamp,
        updated_at=timestamp,
        data_source_id=original.data_source_id if original else author_source(scope),
    )
    if catalog_row is None:
        scope.session.add(
            DashboardRow(
                id=value.dashboard_id,
                request_id=str(request.request_id),
                payload_json=catalog.model_dump_json(),
            )
        )
    else:
        catalog_row.payload_json = catalog.model_dump_json()
    scope.session.add(
        DashboardVersionRow(
            dashboard_id=value.dashboard_id,
            version=value.version,
            request_id=str(request.request_id),
            payload_json=value.model_dump_json(),
        )
    )
    operation = "dashboard.created" if original is None else "dashboard.version.saved"
    await record_ingestion_event(scope, operation, f"{value.dashboard_id}:{value.version}")
    return value
