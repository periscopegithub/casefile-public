from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.database import EvidenceRow
from harbor.dataset_records import IngestionSession
from harbor.dataset_rows import DatasetRevisionRow, DatasetUploadRow
from harbor.source_datasets import row_evidence_ids
from harbor.source_policy import Visibility
from harbor.summary_run_contracts import SummaryRun


def run_inputs(run: SummaryRun) -> tuple[set[str], set[str]]:
    """The uploads a run read its rows from, and the revisions it read."""
    uploads = {row.source.upload_id for row in run.source_rows} | {
        row.reference_source.upload_id for row in run.source_rows if row.reference_source
    }
    revisions = {run.input_revision_id}
    if run.input_manifest and run.input_manifest.reference_manifest:
        revisions.add(run.input_manifest.reference_manifest.revision_id)
    return uploads, revisions


async def run_sources(session: AsyncSession, run: SummaryRun) -> set[str]:
    """The sources of the uploads a run read and of the evidence of every row it read (D-12)."""
    uploads, revisions = run_inputs(run)
    uploads |= set(
        await session.scalars(
            select(DatasetRevisionRow.upload_id).where(DatasetRevisionRow.id.in_(revisions))
        )
    )
    sources = set(
        await session.scalars(
            select(DatasetUploadRow.data_source_id).where(DatasetUploadRow.id.in_(uploads))
        )
    )
    # A reference row's own source id is not stored, so a join reads the whole reference.
    rows: dict[tuple[str, str], set[str] | None] = {}
    for row in run.source_rows:
        key = (row.source.dataset_id, row.source.revision_id)
        known = rows.setdefault(key, set())
        if known is not None:
            known.add(row.source_id)
        if row.reference_source is not None:
            rows[(row.reference_source.dataset_id, row.reference_source.revision_id)] = None
    evidence = await row_evidence_ids(
        session, [(dataset, revision, ids) for (dataset, revision), ids in rows.items()]
    )
    if evidence:
        sources |= set(
            await session.scalars(
                select(EvidenceRow.data_source_id).where(EvidenceRow.id.in_(evidence))
            )
        )
    return sources


async def run_readable(session: AsyncSession, visibility: Visibility, run: SummaryRun) -> bool:
    """A run is read whole: the reader must read every source of its inputs, at read time."""
    if visibility.readable is None:
        return True
    return visibility.allows(await run_sources(session, run))


async def run_visible(scope: IngestionSession, run: SummaryRun) -> bool:
    return await run_readable(scope.session, scope.visibility, run)
