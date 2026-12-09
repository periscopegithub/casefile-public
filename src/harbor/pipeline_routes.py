from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Path
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval
from harbor.config import Settings
from harbor.database import Database, now
from harbor.dataset_records import IngestionSession, record_ingestion_event
from harbor.dataset_routes import ingestion_scope
from harbor.join_reference import resolve_pipeline_reference
from harbor.pipeline_contracts import (
    CreatePipeline,
    Pipeline,
    PipelineRef,
    PipelineVersion,
    SavePipelineVersion,
)
from harbor.pipeline_rows import PipelineRow, PipelineVersionRow


async def get_pipeline(session: AsyncSession, pipeline_id: str) -> Pipeline:
    row = await session.get(PipelineRow, pipeline_id)
    if row is None:
        raise HTTPException(404, "Pipeline not found")
    return Pipeline.model_validate_json(row.payload_json)


async def get_pipeline_version(session: AsyncSession, reference: PipelineRef) -> PipelineVersion:
    row = await session.get(PipelineVersionRow, (reference.pipeline_id, reference.version))
    if row is None:
        raise HTTPException(404, "Pipeline version not found")
    return PipelineVersion.model_validate_json(row.payload_json)


def create_pipeline_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/pipelines")
    provider = ingestion_scope(database, settings)

    @router.get("")
    async def pipelines(scope: Annotated[IngestionSession, Depends(provider)]) -> list[Pipeline]:
        approval.require_proposer(scope.user)
        return [
            Pipeline.model_validate_json(row.payload_json)
            for row in await scope.session.scalars(select(PipelineRow).order_by(PipelineRow.id))
        ]

    @router.post("", status_code=201)
    async def create(
        payload: CreatePipeline, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> Pipeline:
        approval.require_proposer(scope.user)
        if not payload.name.strip():
            raise HTTPException(422, "Pipeline name must not be blank")
        for existing in await pipelines(scope):
            if existing.request_id == payload.request_id:
                if existing.name != payload.name:
                    raise HTTPException(409, "Request ID already used for another pipeline")
                return existing
        value = Pipeline(
            **payload.model_dump(),
            id=str(uuid4()),
            created_by=scope.user.id,
            created_at=now().isoformat(),
        )
        scope.session.add(
            PipelineRow(
                id=value.id,
                request_id=str(value.request_id),
                payload_json=value.model_dump_json(),
            )
        )
        await record_ingestion_event(scope, "pipeline.created", value.id)
        return value

    @router.get("/{pipeline_id}")
    async def inspect(
        pipeline_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> Pipeline:
        approval.require_proposer(scope.user)
        return await get_pipeline(scope.session, pipeline_id)

    @router.get("/{pipeline_id}/versions")
    async def versions(
        pipeline_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> list[PipelineVersion]:
        await inspect(pipeline_id, scope)
        return [
            PipelineVersion.model_validate_json(row.payload_json)
            for row in await scope.session.scalars(
                select(PipelineVersionRow)
                .where(PipelineVersionRow.pipeline_id == pipeline_id)
                .order_by(PipelineVersionRow.version.desc())
            )
        ]

    @router.get("/{pipeline_id}/versions/{version}")
    async def version(
        pipeline_id: str,
        version: Annotated[int, Path(ge=1)],
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> PipelineVersion:
        approval.require_proposer(scope.user)
        return await get_pipeline_version(
            scope.session, PipelineRef(pipeline_id=pipeline_id, version=version)
        )

    @router.post("/{pipeline_id}/versions", status_code=201)
    async def save_version(
        pipeline_id: str,
        payload: SavePipelineVersion,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> PipelineVersion:
        existing = await versions(pipeline_id, scope)
        for item in existing:
            if item.request_id == payload.request_id:
                if item.steps != payload.steps:
                    raise HTTPException(409, "Request ID already used for another recipe version")
                return item
        value = PipelineVersion(
            **payload.model_dump(),
            pipeline_id=pipeline_id,
            version=max((v.version for v in existing), default=0) + 1,
            created_by=scope.user.id,
            created_at=now().isoformat(),
            engine_version="2" if any(step.op == "join" for step in payload.steps) else "1",
        )
        await resolve_pipeline_reference(scope, value)
        scope.session.add(
            PipelineVersionRow(
                pipeline_id=value.pipeline_id,
                version=value.version,
                request_id=str(value.request_id),
                payload_json=value.model_dump_json(),
            )
        )
        await record_ingestion_event(
            scope, "pipeline.version.saved", f"{pipeline_id}:{value.version}"
        )
        return value

    return router
