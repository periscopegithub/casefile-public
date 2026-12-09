from base64 import b64encode
from hashlib import sha256

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.config import Settings
from harbor.dataset_contracts import (
    Dataset,
    DatasetIdentity,
    DatasetRevision,
    DatasetUpload,
    MappingVersion,
    PreviewResult,
)
from harbor.dataset_records import revision_contract
from harbor.dataset_rows import (
    DatasetIdentityRow,
    DatasetMappingRow,
    DatasetRevisionRow,
    DatasetRow,
    DatasetUploadRow,
)
from harbor.import_backup import MaintenanceError
from harbor.pipeline_backup import PipelineArchive, export_pipelines, restore_pipelines
from harbor.quality_backup import QualityArchive
from harbor.schemas import Contract
from harbor.stamping import ROOT_SOURCE


class BackupDatasetRevision(Contract):
    revision: DatasetRevision
    preview: PreviewResult


class DatasetArchive(PipelineArchive, QualityArchive):
    datasets: list[Dataset] = Field(default_factory=list)
    dataset_uploads: list[DatasetUpload] = Field(default_factory=list)
    dataset_mappings: list[MappingVersion] = Field(default_factory=list)
    dataset_revisions: list[BackupDatasetRevision] = Field(default_factory=list)
    dataset_identities: list[DatasetIdentity] = Field(default_factory=list)


async def export_datasets(session: AsyncSession) -> DatasetArchive:
    pipelines = await export_pipelines(session)
    return DatasetArchive(
        **pipelines.model_dump(),
        datasets=[
            Dataset.model_validate_json(row.payload_json)
            for row in await session.scalars(select(DatasetRow).order_by(DatasetRow.id))
        ],
        dataset_uploads=[
            DatasetUpload.model_validate_json(row.payload_json)
            for row in await session.scalars(select(DatasetUploadRow).order_by(DatasetUploadRow.id))
        ],
        dataset_mappings=[
            MappingVersion.model_validate_json(row.payload_json)
            for row in await session.scalars(
                select(DatasetMappingRow).order_by(
                    DatasetMappingRow.dataset_id,
                    DatasetMappingRow.version,
                )
            )
        ],
        dataset_revisions=[
            BackupDatasetRevision(
                revision=await revision_contract(session, row),
                preview=PreviewResult.model_validate_json(row.preview_json),
            )
            for row in await session.scalars(
                select(DatasetRevisionRow).order_by(DatasetRevisionRow.id)
            )
        ],
        dataset_identities=[
            DatasetIdentity.model_validate_json(row.payload_json)
            for row in await session.scalars(
                select(DatasetIdentityRow).order_by(
                    DatasetIdentityRow.dataset_id,
                    DatasetIdentityRow.source_id,
                )
            )
        ],
    )


def dataset_files(settings: Settings, archive: DatasetArchive) -> dict[str, str]:
    files: dict[str, str] = {}
    for digest in sorted({upload.source_sha256 for upload in archive.dataset_uploads}):
        payload = (settings.data_dir / "evidence" / digest).read_bytes()
        if sha256(payload).hexdigest() != digest:
            raise MaintenanceError("Dataset source integrity check failed; backup not written")
        files[digest] = b64encode(payload).decode("ascii")
    return files


async def restore_datasets(session: AsyncSession, archive: DatasetArchive) -> None:
    await restore_pipelines(session, archive)
    for dataset in archive.datasets:
        session.add(
            DatasetRow(
                id=dataset.id,
                request_id=str(dataset.request_id),
                payload_json=dataset.model_dump_json(),
            )
        )
    await session.flush()
    for archived in archive.dataset_uploads:
        upload = archived.model_copy(
            update={"data_source_id": archived.data_source_id or ROOT_SOURCE}
        )
        session.add(
            DatasetUploadRow(
                id=upload.id,
                dataset_id=upload.dataset_id,
                source_sha256=upload.source_sha256,
                data_source_id=upload.data_source_id,
                payload_json=upload.model_dump_json(),
            )
        )
    for mapping in archive.dataset_mappings:
        session.add(
            DatasetMappingRow(
                dataset_id=mapping.dataset_id,
                version=mapping.version,
                request_id=str(mapping.request_id),
                payload_json=mapping.model_dump_json(),
            )
        )
    await session.flush()
    for item in archive.dataset_revisions:
        revision = item.revision
        session.add(
            DatasetRevisionRow(
                id=revision.id,
                dataset_id=revision.dataset_id,
                upload_id=revision.upload_id,
                mapping_version=revision.mapping_version,
                number=revision.number,
                request_id=str(revision.request_id),
                payload_json=revision.model_dump_json(),
                preview_json=item.preview.model_dump_json(),
            )
        )
    await session.flush()
    for identity in archive.dataset_identities:
        session.add(
            DatasetIdentityRow(
                dataset_id=identity.dataset_id,
                source_id=identity.source_id,
                record_id=identity.record_id,
                revision_id=identity.revision_id,
                payload_json=identity.model_dump_json(),
            )
        )
