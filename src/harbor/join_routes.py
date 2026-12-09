from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from harbor import approval
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_records import IngestionSession, get_dataset, get_revision
from harbor.dataset_routes import ingestion_scope
from harbor.dataset_rows import DatasetRevisionRow
from harbor.join_contracts import JoinReference, ReferenceSummary
from harbor.join_reference import eligible_reference, resolve_reference
from harbor.source_datasets import readable_reference, upload_row


async def approved_revisions(scope: IngestionSession) -> list[DatasetRevision]:
    revisions = [
        DatasetRevision.model_validate_json(row.payload_json)
        for row in await scope.session.scalars(
            select(DatasetRevisionRow).order_by(
                DatasetRevisionRow.dataset_id, DatasetRevisionRow.number.desc()
            )
        )
    ]
    return [revision for revision in revisions if eligible_reference(revision)]


async def reference_summary(
    scope: IngestionSession, revision: DatasetRevision, revisions: list[DatasetRevision]
) -> ReferenceSummary:
    dataset = await get_dataset(scope.session, revision.dataset_id)
    snapshot = await resolve_reference(
        scope, JoinReference(dataset_id=dataset.id, revision_id=revision.id)
    )
    newer = next(
        (
            item.id
            for item in revisions
            if item.dataset_id == dataset.id and item.number > revision.number
        ),
        None,
    )
    row_count = await readable_reference(scope, revision, snapshot)
    if row_count is None:
        raise HTTPException(404, "Revision not found")
    return ReferenceSummary(
        manifest=snapshot.manifest,
        dataset_name=dataset.name,
        revision_number=revision.number,
        row_count=row_count,
        fields=snapshot.fields,
        newer_revision_id=newer,
    )


async def reference_summaries(scope: IngestionSession) -> list[ReferenceSummary]:
    revisions = await approved_revisions(scope)
    results: list[ReferenceSummary] = []
    for revision in revisions:
        dataset = await get_dataset(scope.session, revision.dataset_id)
        if dataset.kind != "object":
            continue
        if await upload_row(scope, revision.upload_id) is not None:
            results.append(await reference_summary(scope, revision, revisions))
    return results


def create_join_router(database: Database, settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/api/join-references")
    provider = ingestion_scope(database, settings)

    @router.get("")
    async def list_references(
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> list[ReferenceSummary]:
        approval.require_proposer(scope.user)
        return await reference_summaries(scope)

    @router.get("/{dataset_id}/{revision_id}")
    async def inspect_reference(
        dataset_id: str,
        revision_id: str,
        scope: Annotated[IngestionSession, Depends(provider)],
    ) -> ReferenceSummary:
        approval.require_proposer(scope.user)
        dataset = await get_dataset(scope.session, dataset_id)
        row = await get_revision(scope.session, dataset, revision_id)
        return await reference_summary(
            scope,
            DatasetRevision.model_validate_json(row.payload_json),
            await approved_revisions(scope),
        )

    return router
