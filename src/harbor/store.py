import json
from typing import TYPE_CHECKING
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from harbor.database import WORKSPACE_ID, EvidenceRow, WorkspaceMetaRow, now
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.schemas import AuditEvent, Evidence, Workspace
from harbor.viewer_contracts import ReadOnlyWorkspace, ViewerWorkspace

if TYPE_CHECKING:
    from harbor.ontology_writes import Cause


async def load_workspace(
    session: AsyncSession, *, locked: bool = False, ontology: bool = True
) -> Workspace:
    query = select(WorkspaceMetaRow).where(WorkspaceMetaRow.id == WORKSPACE_ID)
    if locked:
        query = query.with_for_update()
    row = (await session.scalars(query)).one_or_none()
    if row is None:
        raise HTTPException(404, "Not found")
    workspace = workspace_from_row(row)
    if not ontology:
        return workspace
    from harbor.ontology_store import load_ontology

    return await load_ontology(session, workspace)


async def locked_workspace_row(session: AsyncSession) -> WorkspaceMetaRow:
    row = (
        await session.scalars(
            select(WorkspaceMetaRow)
            .where(WorkspaceMetaRow.id == WORKSPACE_ID)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Not found")
    return row


def workspace_from_row(row: WorkspaceMetaRow) -> Workspace:
    return Workspace.model_validate(
        {
            **json.loads(row.workspace_json),
            "meta": {
                "title": row.title,
                "description": row.description,
                "synthetic": row.synthetic,
                "version": row.version,
            },
        }
    )


def with_sources(workspace: Workspace, source_id: str) -> Workspace:
    if all(item.data_source_id for item in workspace.evidence):
        return workspace
    return workspace.model_copy(
        update={
            "evidence": [
                item
                if item.data_source_id
                else item.model_copy(update={"data_source_id": source_id})
                for item in workspace.evidence
            ]
        }
    )


def root_source() -> str:
    from harbor.ontology_writes import ROOT_SOURCE

    return ROOT_SOURCE


def write_workspace_row(row: WorkspaceMetaRow, workspace: Workspace) -> None:
    row.title = workspace.meta.title
    row.description = workspace.meta.description
    row.synthetic = workspace.meta.synthetic
    row.version = workspace.meta.version
    row.workspace_json = workspace.model_dump_json(exclude={"meta", "ontology"})


async def save_workspace(session: AsyncSession, workspace: Workspace) -> None:
    if isinstance(workspace, ViewerWorkspace | ReadOnlyWorkspace):
        raise TypeError("A viewer projection cannot be saved")
    workspace = with_sources(workspace, root_source())
    row = await session.get(WorkspaceMetaRow, WORKSPACE_ID)
    previous = None if row is None else row.workspace_json
    meta = None if row is None else (row.title, row.description, row.synthetic, row.version)
    if row is None:
        row = WorkspaceMetaRow(id=WORKSPACE_ID)
        write_workspace_row(row, workspace)
        session.add(row)
    else:
        write_workspace_row(row, workspace)
    payload = row.workspace_json
    current = (row.title, row.description, row.synthetic, row.version)
    inserted = [
        evidence.id for evidence in workspace.evidence if await put_evidence(session, evidence)
    ]
    await session.flush()
    if payload != previous or current != meta:
        from harbor.change_feed import next_change, workspace_change

        refs, actor, kind, cause_id = workspace_change(previous, payload, inserted)
        await next_change(
            session,
            "workspace",
            actor=actor,
            cause_kind=kind,
            cause_id=cause_id,
            refs=refs,
        )


async def save_workspace_with_ontology(
    session: AsyncSession, workspace: Workspace, cause: "Cause"
) -> None:
    from harbor.change_feed import next_change
    from harbor.ontology_writes import replace_ontology

    if await session.get(WorkspaceMetaRow, WORKSPACE_ID) is not None:
        await next_change(
            session,
            "records",
            actor=cause.actor,
            cause_kind=cause.kind,
            cause_id=cause.id,
        )
    workspace = with_sources(workspace, cause.source_id)
    await save_workspace(session, workspace)
    await replace_ontology(session, workspace, cause)


def append_audit(workspace: Workspace, event: AuditEvent) -> Workspace:
    return workspace.model_copy(update={"audit": [*workspace.audit, event]})


def audit(actor: str, operation: str, target_id: str) -> AuditEvent:
    return AuditEvent(
        id=str(uuid4()),
        actor=actor,
        operation=operation,
        target_id=target_id,
        created_at=now().isoformat(),
        outcome="success",
    )


async def put_evidence(session: AsyncSession, evidence: Evidence) -> bool:
    if not evidence.data_source_id:
        evidence = evidence.model_copy(update={"data_source_id": root_source()})
    row = await session.get(EvidenceRow, evidence.id)
    if row is None:
        session.add(
            EvidenceRow(
                id=evidence.id,
                content=evidence.content,
                payload_json=evidence.model_dump_json(),
                data_source_id=evidence.data_source_id,
            )
        )
        return True
    row.content = evidence.content
    row.payload_json = evidence.model_dump_json()
    row.data_source_id = evidence.data_source_id
    return False


async def graph_is_empty(session: AsyncSession) -> bool:
    for model in (ObjectRow, LinkRow, EvidenceRow):
        if await session.scalar(select(model.id).limit(1)) is not None:
            return False
    return True
