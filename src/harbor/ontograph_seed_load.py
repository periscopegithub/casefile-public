import dataclasses
from pathlib import Path
from typing import Final

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store, stamping
from harbor.config import Settings
from harbor.database import WORKSPACE_ID, Database, WorkspaceMetaRow
from harbor.evidence_files import write_payload
from harbor.ontograph_seed import SeedCounts, build_seed
from harbor.ontograph_seed_schema import adopt_existing_types
from harbor.ontograph_seed_source import SEED_SOURCES, SeedSource, bundled_snapshot
from harbor.ontology import OntologyError
from harbor.org_rows import DataSourceRow, TeamRow
from harbor.schemas import Workspace
from harbor.store import graph_is_empty, load_workspace, save_workspace_with_ontology

__all__ = [
    "NOT_INITIALIZED",
    "SEED_NOT_EMPTY",
    "SeedRefused",
    "database_is_empty",
    "missing_sources",
    "register_sources",
    "run_seed",
    "seed_database",
    "write_evidence_files",
]

SEED_NOT_EMPTY: Final = "harbor seed needs an empty database; nothing was written."
NOT_INITIALIZED: Final = "Run harbor init first"
CHECKSUM_MISMATCH: Final = "Mapped source checksum mismatch"


class SeedRefused(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


async def _present_ids(session: AsyncSession) -> set[str]:
    ids = [source.id for source in SEED_SOURCES]
    return set(await session.scalars(select(DataSourceRow.id).where(DataSourceRow.id.in_(ids))))


async def missing_sources(session: AsyncSession) -> list[SeedSource]:
    present = await _present_ids(session)
    return [source for source in SEED_SOURCES if source.id not in present]


async def register_sources(session: AsyncSession, actor: str) -> int:
    for source in await missing_sources(session):
        await org_store.register_seed_source(
            session, actor, source.label, text_category=source.text_category
        )
    return len(await _present_ids(session))


async def database_is_empty(session: AsyncSession, workspace: Workspace) -> bool:
    return not workspace.proposals and await graph_is_empty(session)


def write_evidence_files(data_dir: Path, workspace: Workspace) -> bool:
    return all(
        write_payload(data_dir, item.content.encode()) == item.file_sha256
        for item in workspace.evidence
    )


async def _initialized(session: AsyncSession) -> bool:
    if not await session.scalar(text("SELECT to_regclass('teams') IS NOT NULL")):
        return False
    if await session.get(WorkspaceMetaRow, WORKSPACE_ID) is None:
        return False
    root = select(TeamRow.id).where(TeamRow.parent_id.is_(None)).limit(1)
    return await session.scalar(root) is not None


async def seed_database(
    session: AsyncSession, data_dir: Path, *, actor: str = "operator"
) -> SeedCounts:
    if not await _initialized(session):
        raise SeedRefused(NOT_INITIALIZED)
    workspace = await load_workspace(session, locked=True)
    if not await database_is_empty(session, workspace):
        raise SeedRefused(SEED_NOT_EMPTY)
    snapshot = bundled_snapshot()
    try:
        seed = build_seed(snapshot)
    except OntologyError as exc:
        raise SeedRefused(str(exc)) from None
    try:
        present = await register_sources(session, actor)
    except org_store.OrgError as error:
        raise SeedRefused(error.detail) from None
    try:
        candidate = adopt_existing_types(seed.workspace, workspace.ontology)
    except OntologyError as exc:
        raise SeedRefused(str(exc)) from None
    candidate = candidate.model_copy(
        update={
            "meta": workspace.meta.model_copy(update={"version": workspace.meta.version + 1}),
            "audit": workspace.audit,
            "hypotheses": workspace.hypotheses,
            "notes": workspace.notes,
            "tasks": workspace.tasks,
            "proposals": workspace.proposals,
            "runs": workspace.runs,
            "merges": workspace.merges,
        }
    )
    if not write_evidence_files(data_dir, candidate):
        raise SeedRefused(CHECKSUM_MISMATCH)
    try:
        await save_workspace_with_ontology(session, candidate, stamping.seed_cause(snapshot.sha256))
    except OntologyError as exc:
        raise SeedRefused(str(exc)) from None
    return dataclasses.replace(seed.counts, sources=present)


async def run_seed(settings: Settings) -> SeedCounts:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return await seed_database(session, settings.data_dir)
    finally:
        await database.close()
