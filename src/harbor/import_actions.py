from dataclasses import dataclass
from hashlib import sha256
from typing import Final

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import stamping
from harbor.chat_rows import ConversationRow
from harbor.config import Settings
from harbor.database import EvidenceRow, JobRow, now
from harbor.evidence_files import write_payload
from harbor.graph_views import GraphViewRow
from harbor.import_contracts import ImportBatch, ImportDecision
from harbor.import_preview import fingerprint
from harbor.import_rows import ExternalIdentityRow, ImportBatchRow
from harbor.jobs import refuse_active_job
from harbor.ontograph_seed import DATASET, build_seed
from harbor.ontograph_seed_load import missing_sources
from harbor.ontograph_seed_schema import TABLE_MAP, adopt_existing_types
from harbor.ontograph_seed_source import parse_snapshot
from harbor.ontology import OntologyError
from harbor.schemas import Workspace
from harbor.store import audit, graph_is_empty, load_workspace, save_workspace_with_ontology

CHANGED: Final = "Workspace changed since preview; create a fresh preview"


@dataclass(frozen=True, slots=True)
class ImportReview:
    actor: str
    decision: ImportDecision
    settings: Settings


async def approve_import(
    session: AsyncSession, row: ImportBatchRow, review: ImportReview
) -> ImportBatch:
    batch = ImportBatch.model_validate_json(row.payload_json)
    check_decision(batch, review.decision)
    if batch.status == "approved":
        return batch
    if batch.status != "ready" or batch.errors:
        raise HTTPException(409, "Batch is not ready for approval")
    workspace = await load_workspace(session, locked=True)
    if workspace.meta.version != batch.expected_version or not await graph_is_empty(session):
        raise HTTPException(409, CHANGED)
    await refuse_active_job(session, "import", "")
    payload = (review.settings.data_dir / "evidence" / batch.source_sha256).read_bytes()
    if sha256(payload).hexdigest() != batch.source_sha256:
        raise HTTPException(409, "Staged source checksum mismatch")
    source = parse_snapshot(payload)
    if source.model_dump_json() != row.source_json:
        raise HTTPException(409, "Staged canonical source mismatch")
    if await missing_sources(session):
        raise HTTPException(409, CHANGED)
    try:
        candidate = adopt_existing_types(build_seed(source).workspace, workspace.ontology)
    except OntologyError as exc:
        raise HTTPException(409, str(exc)) from exc
    candidate = candidate.model_copy(
        update={
            "meta": workspace.meta.model_copy(update={"version": workspace.meta.version + 1}),
            "audit": [*workspace.audit, audit(review.actor, "import.approve", batch.id)],
            "hypotheses": workspace.hypotheses,
            "notes": workspace.notes,
            "tasks": workspace.tasks,
            "proposals": workspace.proposals,
            "runs": workspace.runs,
            "merges": workspace.merges,
        }
    )
    for item in candidate.evidence:
        digest = write_payload(review.settings.data_dir, item.content.encode())
        if digest != item.file_sha256:
            raise HTTPException(409, "Mapped source checksum mismatch")
    try:
        await save_workspace_with_ontology(
            session, candidate, stamping.import_cause(review.actor, batch.id)
        )
    except OntologyError as exc:
        raise HTTPException(409, str(exc)) from exc
    for source_row in source.rows:
        if source_row.table in TABLE_MAP:
            source_id = str(source_row.values["id"])
            session.add(
                ExternalIdentityRow(
                    dataset=DATASET,
                    source_type=source_row.table,
                    source_id=source_id,
                    object_id=source_id,
                    batch_id=batch.id,
                    locator=source_row.locator,
                )
            )
    batch = batch.model_copy(
        update={"status": "approved", "reviewed_by": review.actor, "reviewed_at": now().isoformat()}
    )
    row.payload_json = batch.model_dump_json()
    row.applied_fingerprint = fingerprint(await load_workspace(session))
    row.applied_version = candidate.meta.version
    return batch


def check_decision(batch: ImportBatch, decision: ImportDecision) -> None:
    if (
        decision.source_sha256 != batch.source_sha256
        or decision.expected_version != batch.expected_version
    ):
        raise HTTPException(409, "Decision does not match the reviewed batch")


async def rollback_import(
    session: AsyncSession, row: ImportBatchRow, review: ImportReview
) -> ImportBatch:
    batch = ImportBatch.model_validate_json(row.payload_json)
    check_decision(batch, review.decision)
    if batch.status == "rolled_back":
        return batch
    if batch.status != "approved":
        raise HTTPException(409, "Only an approved batch can be rolled back")
    workspace = await load_workspace(session, locked=True)
    if (
        workspace.meta.version != row.applied_version
        or fingerprint(workspace) != row.applied_fingerprint
    ):
        raise HTTPException(409, "Workspace was edited after import; reconcile before rollback")
    for probe in (
        select(GraphViewRow.id),
        select(ConversationRow.id),
        select(JobRow.id).where(JobRow.kind != "admin_test"),
    ):
        if await session.scalar(probe.limit(1)):
            raise HTTPException(
                409, "Workspace has saved views, conversations or jobs; reconcile before rollback"
            )
    await session.execute(
        delete(ExternalIdentityRow).where(ExternalIdentityRow.batch_id == batch.id)
    )
    empty = Workspace(
        meta=workspace.meta.model_copy(update={"version": workspace.meta.version + 1}),
        evidence=[],
        hypotheses=[],
        ontology=workspace.ontology.model_copy(
            update={"objects": [], "assertions": [], "links": []}
        )
        if workspace.ontology
        else None,
        notes=workspace.notes,
        tasks=workspace.tasks,
        proposals=workspace.proposals,
        runs=workspace.runs,
        merges=workspace.merges,
        audit=[*workspace.audit, audit(review.actor, "import.rollback", batch.id)],
    )
    await save_workspace_with_ontology(
        session, empty, stamping.rollback_cause(review.actor, batch.id)
    )
    await session.flush()
    await session.execute(delete(EvidenceRow))
    batch = batch.model_copy(
        update={
            "status": "rolled_back",
            "reviewed_by": review.actor,
            "reviewed_at": now().isoformat(),
        }
    )
    row.payload_json = batch.model_dump_json()
    return batch
