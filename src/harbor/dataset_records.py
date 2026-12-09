from dataclasses import dataclass
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import JobRow
from harbor.dataset_contracts import (
    Dataset,
    DatasetIdentity,
    DatasetRevision,
    DatasetUpload,
    MappingVersion,
)
from harbor.dataset_parser import DatasetError
from harbor.dataset_preview import PreviewContext
from harbor.dataset_rows import (
    DatasetIdentityRow,
    DatasetMappingRow,
    DatasetRevisionRow,
    DatasetRow,
    DatasetUploadRow,
)
from harbor.schemas import Workspace
from harbor.source_policy import Visibility
from harbor.store import (
    append_audit,
    audit,
    locked_workspace_row,
    workspace_from_row,
    write_workspace_row,
)


@dataclass(frozen=True, slots=True)
class IngestionSession:
    session: AsyncSession
    settings: Settings
    user: Identity
    workspace: Workspace
    visibility: Visibility


async def record_ingestion_event(scope: IngestionSession, operation: str, target_id: str) -> None:
    row = await locked_workspace_row(scope.session)
    aggregate = workspace_from_row(row)
    write_workspace_row(row, append_audit(aggregate, audit(scope.user.id, operation, target_id)))


async def get_dataset(session: AsyncSession, dataset_id: str) -> Dataset:
    row = await session.get(DatasetRow, dataset_id)
    if row is None:
        raise HTTPException(404, "Dataset not found")
    return Dataset.model_validate_json(row.payload_json)


async def get_upload(session: AsyncSession, dataset: Dataset, upload_id: str) -> DatasetUpload:
    row = await session.get(DatasetUploadRow, upload_id)
    if row is None or row.dataset_id != dataset.id:
        raise HTTPException(404, "Upload not found")
    return DatasetUpload.model_validate_json(row.payload_json)


async def get_mapping(session: AsyncSession, dataset: Dataset, version: int) -> MappingVersion:
    row = await session.get(DatasetMappingRow, (dataset.id, version))
    if row is None:
        raise HTTPException(404, "Mapping version not found")
    return MappingVersion.model_validate_json(row.payload_json)


async def identities(session: AsyncSession) -> list[DatasetIdentity]:
    return [
        DatasetIdentity.model_validate_json(row.payload_json)
        for row in await session.scalars(
            select(DatasetIdentityRow).order_by(
                DatasetIdentityRow.dataset_id, DatasetIdentityRow.source_id
            )
        )
    ]


async def get_revision(
    session: AsyncSession, dataset: Dataset, revision_id: str
) -> DatasetRevisionRow:
    row = await session.get(DatasetRevisionRow, revision_id, with_for_update=True)
    if row is None or row.dataset_id != dataset.id:
        raise HTTPException(404, "Revision not found")
    return row


async def revision_contract(session: AsyncSession, row: DatasetRevisionRow) -> DatasetRevision:
    value = DatasetRevision.model_validate_json(row.payload_json)
    if value.status in {"queued", "running"}:
        job = await session.get(JobRow, value.job_id)
        if job is None:
            return value.model_copy(update={"status": "failed"})
        if job.status in {"queued", "running", "cancelled", "failed"}:
            return value.model_copy(update={"status": job.status})
    return value


def read_upload(settings: Settings, upload: DatasetUpload) -> bytes:
    raw = (settings.data_dir / "evidence" / upload.source_sha256).read_bytes()
    if sha256(raw).hexdigest() != upload.source_sha256:
        raise DatasetError("Original upload checksum mismatch")
    return raw


async def preview_context(scope: IngestionSession, revision: DatasetRevision) -> PreviewContext:
    from harbor.join_reference import resolve_pipeline_reference
    from harbor.pipeline_routes import get_pipeline_version
    from harbor.quality_store import get_quality_policy

    dataset = await get_dataset(scope.session, revision.dataset_id)
    ontology = scope.workspace.ontology
    if ontology is None:
        raise DatasetError("No ontology definitions exist yet")
    pipeline = (
        await get_pipeline_version(scope.session, revision.pipeline) if revision.pipeline else None
    )
    reference = await resolve_pipeline_reference(scope, pipeline)
    if (reference.manifest if reference else None) != revision.reference_manifest:
        raise DatasetError("Reference binding changed; create a new preview")
    if reference is not None and dataset.kind != "object":
        raise DatasetError("Join pipelines require an object dataset")
    return PreviewContext(
        dataset=dataset,
        upload=await get_upload(scope.session, dataset, revision.upload_id),
        mapping=await get_mapping(scope.session, dataset, revision.mapping_version),
        ontology=ontology,
        identities=await identities(scope.session),
        pipeline=pipeline,
        reference=reference,
        quality_policy=await get_quality_policy(
            scope.session, dataset, revision.quality_policy_version
        )
        if revision.quality_policy_version is not None
        else None,
        type_version=revision.type_version,
    )
