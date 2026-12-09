from collections.abc import AsyncIterator, Callable
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import approval, org_store, source_policy, type_store
from harbor.auth import Identity, identify, require_member
from harbor.config import Settings
from harbor.database import Database, now
from harbor.dataset_contracts import (
    CreateDataset,
    Dataset,
    DatasetIdentity,
    MappingVersion,
    SaveMapping,
)
from harbor.dataset_mapping import retired_properties, validate_mapping
from harbor.dataset_parser import DatasetError
from harbor.dataset_records import IngestionSession, get_dataset, identities, record_ingestion_event
from harbor.dataset_rows import DatasetMappingRow, DatasetRow
from harbor.store import load_workspace

ScopeProvider = Callable[..., AsyncIterator[IngestionSession]]


async def require_usable_type(
    session: AsyncSession, kind: Literal["object", "relationship"], type_id: str
) -> None:
    status = await type_store.status_of(session, "object" if kind == "object" else "link", type_id)
    if status == "deprecated":
        raise HTTPException(422, "This type is deprecated")


def ingestion_scope(database: Database, settings: Settings) -> ScopeProvider:
    async def identity(request: Request) -> Identity:
        return await identify(request, settings)

    async def scope(
        user: Annotated[Identity, Depends(identity)],
    ) -> AsyncIterator[IngestionSession]:
        try:
            async with database.sessions.begin() as session:
                member = await require_member(session, user)
                workspace = await load_workspace(session, locked=True)
                await org_store.share_lock(session)
                member = await require_member(session, member, lock=True)
                visibility = await source_policy.visibility_for(session, member)
                yield IngestionSession(session, settings, member, workspace, visibility)
        except DatasetError as exc:
            raise HTTPException(422, str(exc)) from exc

    return scope


def create_dataset_router(database: Database, settings: Settings) -> APIRouter:
    from harbor.dataset_revision_routes import revision_router
    from harbor.dataset_upload_routes import upload_router
    from harbor.quality_routes import quality_router

    router = APIRouter(prefix="/api/datasets")
    provider = ingestion_scope(database, settings)

    @router.get("")
    async def list_datasets(scope: Annotated[IngestionSession, Depends(provider)]) -> list[Dataset]:
        return [
            Dataset.model_validate_json(row.payload_json)
            for row in await scope.session.scalars(select(DatasetRow).order_by(DatasetRow.id))
        ]

    @router.post("", status_code=201)
    async def create(
        payload: CreateDataset, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> Dataset:
        approval.require_proposer(scope.user)
        prior = await scope.session.scalar(
            select(DatasetRow).where(DatasetRow.request_id == str(payload.request_id))
        )
        if prior:
            value = Dataset.model_validate_json(prior.payload_json)
            if (
                CreateDataset.model_validate(
                    value.model_dump(include=set(CreateDataset.model_fields))
                )
                != payload
            ):
                raise HTTPException(409, "Request ID already used for another dataset")
            return value
        ontology = scope.workspace.ontology
        if ontology is None or not payload.name.strip():
            raise HTTPException(422, "An existing ontology and nonblank dataset name are required")
        definitions = ontology.object_types if payload.kind == "object" else ontology.link_types
        if not any(
            (t.id, t.version) == (payload.type_id, payload.type_version) for t in definitions
        ):
            raise HTTPException(422, "Unknown existing type version")
        await require_usable_type(scope.session, payload.kind, payload.type_id)
        value = Dataset(
            **payload.model_dump(),
            id=str(uuid4()),
            created_by=scope.user.id,
            created_at=now().isoformat(),
        )
        scope.session.add(
            DatasetRow(
                id=value.id,
                request_id=str(payload.request_id),
                payload_json=value.model_dump_json(),
            )
        )
        await record_ingestion_event(scope, "dataset.created", value.id)
        return value

    @router.get("/{dataset_id}/mappings")
    async def mappings(
        dataset_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> list[MappingVersion]:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        return [
            MappingVersion.model_validate_json(row.payload_json)
            for row in await scope.session.scalars(
                select(DatasetMappingRow)
                .where(DatasetMappingRow.dataset_id == dataset.id)
                .order_by(DatasetMappingRow.version.desc())
            )
        ]

    @router.post("/{dataset_id}/mappings", status_code=201)
    async def mapping(
        dataset_id: str, payload: SaveMapping, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> MappingVersion:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        existing = await mappings(dataset_id, scope)
        for value in existing:
            if value.request_id == payload.request_id:
                if (
                    SaveMapping.model_validate(
                        value.model_dump(include=set(SaveMapping.model_fields))
                    )
                    != payload
                ):
                    raise HTTPException(409, "Request ID already used for another mapping")
                return value
        if scope.workspace.ontology is None:
            raise HTTPException(422, "Existing type definitions required")
        validate_mapping(dataset, payload, scope.workspace.ontology)
        await require_usable_type(scope.session, dataset.kind, dataset.type_id)
        if retired_properties(dataset, payload, scope.workspace.ontology):
            raise HTTPException(422, "This property is retired")
        for endpoint in (payload.source, payload.target):
            if endpoint:
                target = await get_dataset(scope.session, endpoint.dataset_id)
                if target.kind != "object":
                    raise HTTPException(422, "Endpoints must reference object datasets")
        value = MappingVersion(
            **payload.model_dump(),
            dataset_id=dataset.id,
            version=max((m.version for m in existing), default=0) + 1,
            created_by=scope.user.id,
            created_at=now().isoformat(),
        )
        scope.session.add(
            DatasetMappingRow(
                dataset_id=dataset.id,
                version=value.version,
                request_id=str(payload.request_id),
                payload_json=value.model_dump_json(),
            )
        )
        await record_ingestion_event(
            scope, "dataset.mapping.saved", f"{dataset.id}:{value.version}"
        )
        return value

    @router.get("/{dataset_id}/history")
    async def history(
        dataset_id: str, scope: Annotated[IngestionSession, Depends(provider)]
    ) -> list[DatasetIdentity]:
        from harbor.source_datasets import readable_identities

        await get_dataset(scope.session, dataset_id)
        return await readable_identities(
            scope, [i for i in await identities(scope.session) if i.dataset_id == dataset_id]
        )

    router.include_router(upload_router(provider))
    router.include_router(revision_router(provider))
    router.include_router(quality_router(provider))
    return router
