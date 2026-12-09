from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import Dataset, DatasetRevision
from harbor.dataset_parser import DatasetError
from harbor.dataset_records import IngestionSession, revision_contract
from harbor.dataset_routes import ingestion_scope
from harbor.dataset_rows import DatasetRevisionRow, DatasetRow
from harbor.operations_contracts import Consumer, DatasetOperation, Dependency
from harbor.source_datasets import readable_revision


async def operation_summary(scope: IngestionSession) -> list[DatasetOperation]:
    from harbor.quality_store import get_active_policy
    from harbor.summary_operations import summary_consumers

    datasets = {
        row.id: Dataset.model_validate_json(row.payload_json)
        for row in await scope.session.scalars(select(DatasetRow))
    }
    revisions: list[DatasetRevision] = []
    for row in await scope.session.scalars(
        select(DatasetRevisionRow).order_by(DatasetRevisionRow.number)
    ):
        readable = await readable_revision(scope, await revision_contract(scope.session, row))
        if readable is not None:
            revisions.append(readable)
    published = {value.id: value for value in revisions if value.status == "approved"}
    summaries = await summary_consumers(scope, revisions)
    latest_published: dict[str, DatasetRevision] = {}
    latest_run: dict[str, DatasetRevision] = {}
    for value in revisions:
        if value.status == "approved":
            latest_published[value.dataset_id] = value
        latest_run[value.dataset_id] = value
    result: list[DatasetOperation] = []
    for dataset in sorted(datasets.values(), key=lambda item: (item.name, item.id)):
        approved = latest_published.get(dataset.id)
        current = approved or latest_run.get(dataset.id)
        manifest = current.reference_manifest if current else None
        upstream = None
        if manifest:
            reference = published.get(manifest.revision_id)
            latest = latest_published.get(manifest.dataset_id)
            reference_dataset = datasets.get(manifest.dataset_id)
            if reference is None or latest is None or reference_dataset is None:
                # A reader sees the dependency only through revisions she reads, never an error.
                if scope.visibility.readable is None:
                    raise DatasetError("Published dependency is missing its pinned reference")
            else:
                upstream = Dependency(
                    dataset_id=manifest.dataset_id,
                    dataset_name=reference_dataset.name,
                    revision_id=reference.id,
                    revision_number=reference.number,
                    latest_revision_id=latest.id,
                    latest_revision_number=latest.number,
                    newer_available=latest.number > reference.number,
                )
        active = await get_active_policy(scope.session, dataset)
        result.append(
            DatasetOperation(
                dataset=dataset,
                latest_published=approved,
                latest_run=latest_run.get(dataset.id),
                active_quality_version=active.version if active else None,
                upstream=upstream,
                summary_consumers=summaries.get(dataset.id, []),
                downstream=[
                    Consumer(
                        dataset_id=consumer.dataset_id,
                        dataset_name=datasets[consumer.dataset_id].name,
                        revision_id=consumer.id,
                        revision_number=consumer.number,
                    )
                    for consumer in sorted(latest_published.values(), key=lambda item: item.id)
                    if consumer.reference_manifest
                    and consumer.reference_manifest.dataset_id == dataset.id
                ],
            )
        )
    return result


def create_operations_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/operations")
    provider = ingestion_scope(database, settings)

    @router.get("")
    async def operations(
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> list[DatasetOperation]:
        return await operation_summary(scope)

    return router
