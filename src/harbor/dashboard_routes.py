from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy import select

from harbor import approval
from harbor.config import Settings
from harbor.dashboard_contracts import (
    CreateDashboard,
    Dashboard,
    DashboardVersion,
    ResolvedDashboardPanel,
    SaveDashboardVersion,
)
from harbor.dashboard_resolution import readable_version, resolve_panel
from harbor.dashboard_rows import DashboardRow, DashboardVersionRow
from harbor.dashboard_store import dashboard_visible, get_dashboard, get_version, save_dashboard
from harbor.database import Database
from harbor.dataset_records import IngestionSession
from harbor.dataset_routes import ingestion_scope


def create_dashboard_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/dashboards")
    provider = ingestion_scope(database, settings)

    @router.get("")
    async def catalog(scope: Annotated[IngestionSession, Depends(provider)]) -> list[Dashboard]:
        rows = await scope.session.scalars(select(DashboardRow).order_by(DashboardRow.id))
        values = [Dashboard.model_validate_json(row.payload_json) for row in rows]
        return [value for value in values if dashboard_visible(scope, value)]

    @router.post("", status_code=201)
    async def create(
        payload: CreateDashboard, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> DashboardVersion:
        approval.require_proposer(scope.user)
        return await readable_version(scope, await save_dashboard(scope, None, payload))

    @router.get("/{dashboard_id}")
    async def latest(
        dashboard_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> DashboardVersion:
        row = await get_dashboard(scope, dashboard_id)
        value = Dashboard.model_validate_json(row.payload_json)
        return await readable_version(scope, await get_version(scope, dashboard_id, value.version))

    @router.get("/{dashboard_id}/versions")
    async def versions(
        dashboard_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> list[DashboardVersion]:
        await get_dashboard(scope, dashboard_id)
        numbers = await scope.session.scalars(
            select(DashboardVersionRow.version)
            .where(DashboardVersionRow.dashboard_id == dashboard_id)
            .order_by(DashboardVersionRow.version.desc())
        )
        return [
            await readable_version(scope, await get_version(scope, dashboard_id, version))
            for version in numbers
        ]

    @router.get("/{dashboard_id}/versions/{version}")
    async def inspect_version(
        dashboard_id: str,
        version: Annotated[int, Path(ge=1)],
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> DashboardVersion:
        return await readable_version(scope, await get_version(scope, dashboard_id, version))

    @router.post("/{dashboard_id}/versions", status_code=201)
    async def save(
        dashboard_id: str,
        payload: SaveDashboardVersion,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> DashboardVersion:
        approval.require_proposer(scope.user)
        return await readable_version(scope, await save_dashboard(scope, dashboard_id, payload))

    @router.get("/{dashboard_id}/versions/{version}/panels/{panel_id}")
    async def panel(
        dashboard_id: str,
        version: Annotated[int, Path(ge=1)],
        panel_id: str,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> ResolvedDashboardPanel:
        value = await get_version(scope, dashboard_id, version)
        candidate = next((item for item in value.panels if item.id == panel_id), None)
        resolved = None if candidate is None else await resolve_panel(scope, candidate)
        if resolved is None or resolved.status == "unavailable":
            raise HTTPException(404, "Dashboard panel not found")
        return resolved

    return router
