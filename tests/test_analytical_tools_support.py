from base64 import b64decode
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import pytest
from sqlalchemy import ScalarResult, Select, create_engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session
from test_summary_backup_result import published_history

from harbor import analytical_references, analytical_tools
from harbor.assistant.tool_plugins.case_timeline import tool as case_timeline
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Base
from harbor.dataset_records import IngestionSession
from harbor.dataset_rows import DatasetRevisionRow, DatasetRow, DatasetUploadRow
from harbor.maintenance import Backup
from harbor.ontology_contracts import ObjectRecord, ObjectType, PropertyAssertion
from harbor.schemas import graph_entities
from harbor.source_policy import ALLOW_ALL
from harbor.summary_rows import SummaryRow, SummaryRunRow, SummaryVersionRow

Row = TypeVar("Row", bound=Base)


@dataclass(frozen=True, slots=True)
class AnalyticalLab:
    scope: IngestionSession
    database: Session
    archive: Backup


def populate(session: Session, archive: Backup) -> None:
    for value in archive.summaries:
        session.add(
            SummaryRow(
                id=value.id,
                request_id=str(value.request_id),
                payload_json=value.model_dump_json(),
            )
        )
    for value in archive.summary_versions:
        session.add(
            SummaryVersionRow(
                summary_id=value.summary_id,
                version=value.version,
                request_id=str(value.request_id),
                payload_json=value.model_dump_json(),
            )
        )
    for item in archive.summary_runs:
        value = item.run
        session.add(
            SummaryRunRow(
                id=value.id,
                summary_id=value.summary_id,
                request_id=str(value.request_id),
                payload_json=value.model_dump_json(),
                publication_sha256=item.publication_sha256,
            )
        )
    for value in archive.datasets:
        session.add(
            DatasetRow(
                id=value.id,
                request_id=str(value.request_id),
                payload_json=value.model_dump_json(),
            )
        )
    for value in archive.dataset_uploads:
        session.add(
            DatasetUploadRow(
                id=value.id,
                dataset_id=value.dataset_id,
                source_sha256=value.source_sha256,
                payload_json=value.model_dump_json(),
                data_source_id=value.data_source_id or "T0001",
            )
        )
    for item in archive.dataset_revisions:
        value = item.revision
        session.add(
            DatasetRevisionRow(
                id=value.id,
                dataset_id=value.dataset_id,
                upload_id=value.upload_id,
                mapping_version=value.mapping_version,
                number=value.number,
                request_id=str(value.request_id),
                payload_json=value.model_dump_json(),
                preview_json=item.preview.model_dump_json(),
            )
        )
    session.commit()


async def lab_object_records(
    scope: IngestionSession, object_id: str
) -> tuple[ObjectRecord, list[PropertyAssertion]] | None:
    ontology = scope.workspace.ontology
    record = next((o for o in ontology.objects if o.id == object_id), None) if ontology else None
    if record is None or ontology is None:
        return None
    assertions = sorted(
        (a for a in ontology.assertions if a.object_id == object_id), key=lambda a: a.id
    )
    return record, assertions


async def lab_object_type(scope: IngestionSession, type_id: str, version: int) -> ObjectType | None:
    ontology = scope.workspace.ontology
    types = ontology.object_types if ontology else []
    return next((t for t in types if (t.id, t.version) == (type_id, version)), None)


async def lab_object_names(scope: IngestionSession, ids: set[str]) -> dict[str, str]:
    return {e.id: e.name for e in graph_entities(scope.workspace.ontology) if e.id in ids}


def use_in_memory_ontology(monkeypatch: pytest.MonkeyPatch) -> None:
    """The lab keeps its ontology in the workspace; the real lookups read ontology tables."""
    monkeypatch.setattr(analytical_tools, "object_records", lab_object_records)
    monkeypatch.setattr(analytical_references, "object_type", lab_object_type)
    monkeypatch.setattr(case_timeline, "object_names", lab_object_names)


@pytest.fixture
def analytical_lab(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[AnalyticalLab]:
    use_in_memory_ontology(monkeypatch)
    archive = published_history()
    directory = tmp_path / "evidence"
    directory.mkdir()
    for digest, content in archive.files.items():
        (directory / digest).write_bytes(b64decode(content))
    engine = create_engine("sqlite://")
    for row_type in (
        SummaryRow,
        SummaryVersionRow,
        SummaryRunRow,
        DatasetRow,
        DatasetUploadRow,
        DatasetRevisionRow,
    ):
        Base.metadata.tables[row_type.__tablename__].create(engine)
    with Session(engine) as session:
        populate(session, archive)
        async_session = AsyncSession()

        async def get(entity: type[Row], ident: str | tuple[str | int, ...]) -> Row | None:
            with session.no_autoflush:
                return session.get(entity, ident)

        async def scalars(statement: Select[tuple[Row]]) -> ScalarResult[Row]:
            with session.no_autoflush:
                return session.scalars(statement)

        monkeypatch.setattr(async_session, "get", get)
        monkeypatch.setattr(async_session, "scalars", scalars)
        scope = IngestionSession(
            async_session,
            Settings(data_dir=tmp_path),
            Identity(id="reviewer"),
            archive.workspaces[0],
            ALLOW_ALL,
        )
        yield AnalyticalLab(scope, session, archive)
    engine.dispose()
