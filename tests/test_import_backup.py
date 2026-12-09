import re
from base64 import b64decode, b64encode
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from typing import Final

import httpx
import org_fixture
import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_api import approved as approved
from test_import_api import jade as jade

from harbor.config import Settings
from harbor.database import Database, WorkspaceMetaRow
from harbor.import_contracts import ImportBatch
from harbor.import_rows import ExternalIdentityRow, ImportBatchRow
from harbor.main import create_app
from harbor.maintenance import Backup, Envelope, MaintenanceError, export_backup, import_backup
from harbor.ontograph_seed_source import SourceSnapshot
from harbor.schemas import Workspace, graph_entities

pytestmark = pytest.mark.anyio
BASE: Final = "/api/imports"
EMPTY_GRAPH: Final = "Import needs an empty graph"
MISSING_SOURCE: Final = "Staged source missing or checksum mismatch"
CORRUPTIONS: Final = {
    "bytes": "Original source checksum mismatch",
    "missing": MISSING_SOURCE,
    "digest": MISSING_SOURCE,
    "canonical": "Staged canonical source mismatch",
    "workspace": "Import batch workspace is missing or batch is duplicated",
}


@asynccontextmanager
async def api(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {settings.development_token.get_secret_value()}"},
        ) as client:
            yield client


async def restore_approver(settings: Settings) -> None:
    """Restore rebuilds no Teams until Task 15: build the helper approver's Team again."""
    await org_fixture.member(settings, org_fixture.APPROVER, "approver")


def rewrite(path: Path, snapshot: Backup) -> None:
    payload = snapshot.model_dump_json()
    path.write_text(
        Envelope(payload=payload, sha256=sha256(payload.encode()).hexdigest()).model_dump_json()
    )


@pytest.fixture
async def approved_backup(settings: Settings, approved: ImportBatch) -> Path:
    destination = settings.data_dir / "approved-backup.json"
    await export_backup(settings, destination)
    return destination


@pytest.fixture
async def staged_backup(settings: Settings, client: httpx.AsyncClient, jade: None) -> Path:
    response = await client.post(f"{BASE}/preview")
    assert response.status_code == 200
    destination = settings.data_dir / "staged-backup.json"
    await export_backup(settings, destination)
    return destination


async def test_approved_roundtrip_preserves_imports_and_replays_same_hash(
    approved_backup: Path,
    restore_settings: Settings,
) -> None:
    # Given an approved import and its immutable sources.
    original = read_backup(approved_backup)
    assert original.version == 21
    assert len(original.imports) == 1
    assert len(original.external_identities) == 165
    batch = original.imports[0].batch
    # When restored and re-exported through the real database.
    await import_backup(restore_settings, approved_backup)
    await restore_approver(restore_settings)
    destination = restore_settings.data_dir / "roundtrip.json"
    await export_backup(restore_settings, destination)
    restored = read_backup(destination)
    # Then metadata, raw sources, workspace state, and identities are unchanged.
    assert restored.imports == original.imports
    assert restored.external_identities == original.external_identities
    assert restored.files == original.files
    assert restored.workspaces == original.workspaces
    async with api(restore_settings) as client:
        before = (await client.get("/api/workspace")).content
        replay = await client.post(f"{BASE}/preview")
        assert replay.status_code == 409, replay.text
        assert replay.json() == {"detail": EMPTY_GRAPH}
        approved = await client.post(
            f"{BASE}/{batch.id}/approve",
            json={
                "source_sha256": batch.source_sha256,
                "expected_version": batch.expected_version,
                "acknowledged": True,
            },
            headers=org_fixture.APPROVER_HEADERS,
        )
        assert approved.status_code == 200
        assert ImportBatch.model_validate_json(approved.content) == batch
        assert (await client.get("/api/workspace")).content == before
        raw = await client.get(f"{BASE}/{batch.id}/source")
        assert raw.content == b64decode(original.files[batch.source_sha256])
        canonical = await client.get(f"{BASE}/{batch.id}/canonical")
        assert canonical.text == original.imports[0].source_json


async def test_pending_roundtrip_preserves_preview_source_and_can_approve(
    staged_backup: Path,
    restore_settings: Settings,
) -> None:
    # Given a staged import with no workspace evidence.
    original = read_backup(staged_backup)
    assert len(original.imports) == 1
    batch = original.imports[0].batch
    assert batch.status == "ready"
    assert original.external_identities == []
    assert all(not w.evidence for w in original.workspaces)
    assert batch.source_sha256 in original.files
    # When the pending preview is restored and exported.
    await import_backup(restore_settings, staged_backup)
    await restore_approver(restore_settings)
    destination = restore_settings.data_dir / "pending-roundtrip.json"
    await export_backup(restore_settings, destination)
    # Then the same preview replays and its saved bytes remain approvable.
    assert read_backup(destination) == original
    async with api(restore_settings) as client:
        replay = await client.post(f"{BASE}/preview")
        assert ImportBatch.model_validate_json(replay.content) == batch
        response = await client.post(
            f"{BASE}/{batch.id}/approve",
            json={
                "source_sha256": batch.source_sha256,
                "expected_version": batch.expected_version,
                "acknowledged": True,
            },
            headers=org_fixture.APPROVER_HEADERS,
        )
        assert response.status_code == 200, response.text
        workspace = Workspace.model_validate_json((await client.get("/api/workspace")).content)
        assert len(graph_entities(workspace.ontology)) == 165
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            assert len(list(await session.scalars(select(ExternalIdentityRow)))) == 165
    finally:
        await database.close()


@pytest.mark.parametrize("corruption", list(CORRUPTIONS))
async def test_restore_rejects_corrupt_staged_source_before_writing_the_workspace(
    staged_backup: Path,
    restore_settings: Settings,
    corruption: str,
) -> None:
    # Given a checksum-valid envelope containing invalid import provenance.
    original = read_backup(staged_backup)
    imported = original.imports[0]
    files = dict(original.files)
    workspaces = original.workspaces
    if corruption == "bytes":
        files[imported.batch.source_sha256] = b64encode(b"changed").decode()
    if corruption == "missing":
        files.pop(imported.batch.source_sha256)
    if corruption == "digest":
        imported = imported.model_copy(
            update={
                "batch": imported.batch.model_copy(update={"source_sha256": "0" * 64}),
            }
        )
    if corruption == "workspace":
        workspaces = []
    if corruption == "canonical":
        source = SourceSnapshot.model_validate_json(imported.source_json)
        first = source.rows[0].model_copy(update={"values": {"id": "forged"}})
        source = source.model_copy(update={"rows": [first, *source.rows[1:]]})
        imported = imported.model_copy(update={"source_json": source.model_dump_json()})
    rewrite(
        staged_backup,
        original.model_copy(
            update={"imports": [imported], "files": files, "workspaces": workspaces}
        ),
    )
    database = Database(restore_settings)
    try:
        await database.initialize()
        # When restore validates the source, then it rejects the backup atomically.
        with pytest.raises(MaintenanceError, match=f"^{re.escape(CORRUPTIONS[corruption])}$"):
            await import_backup(restore_settings, staged_backup)
        async with database.sessions() as session:
            assert list(await session.scalars(select(WorkspaceMetaRow))) == []
            assert list(await session.scalars(select(ImportBatchRow))) == []
        assert not (restore_settings.data_dir / "evidence").exists()
    finally:
        await database.close()


@pytest.mark.parametrize("field", ["object_id", "batch_id"])
async def test_restore_rejects_external_identity_outside_restored_scope(
    approved_backup: Path,
    restore_settings: Settings,
    field: str,
) -> None:
    # Given a forged identity with a missing object or batch target.
    original = read_backup(approved_backup)
    identity = original.external_identities[0].model_copy(update={field: "absent"})
    rewrite(approved_backup, original.model_copy(update={"external_identities": [identity]}))
    # When / Then
    with pytest.raises(
        MaintenanceError, match="^External identity references a missing object or batch$"
    ):
        await import_backup(restore_settings, approved_backup)


async def test_export_before_any_import_has_empty_import_sections(settings: Settings) -> None:
    # Given a fresh schema where no import was ever staged.
    destination = settings.data_dir / "pre-import.json"
    # When it is exported.
    await export_backup(settings, destination)
    # Then the import sections are empty and the payload keeps inner version 21.
    snapshot = read_backup(destination)
    assert snapshot.version == 21
    assert snapshot.imports == snapshot.external_identities == []


async def test_rolled_back_import_retains_raw_source_without_workspace_evidence(
    settings: Settings,
    restore_settings: Settings,
    approved: ImportBatch,
) -> None:
    # Given a rolled-back import with no remaining evidence or external identities.
    async with api(settings) as client:
        response = await client.post(
            f"{BASE}/{approved.id}/rollback",
            json={
                "source_sha256": approved.source_sha256,
                "expected_version": approved.expected_version,
                "acknowledged": True,
            },
            headers=org_fixture.APPROVER_HEADERS,
        )
        assert response.status_code == 200, response.text
    destination = settings.data_dir / "rolled-back.json"
    await export_backup(settings, destination)
    original = read_backup(destination)
    assert original.imports[0].batch.status == "rolled_back"
    assert all(not workspace.evidence for workspace in original.workspaces)
    assert original.external_identities == []
    # When restored and exported into a fresh database.
    await import_backup(restore_settings, destination)
    await restore_approver(restore_settings)
    restored = restore_settings.data_dir / "rolled-back-roundtrip.json"
    await export_backup(restore_settings, restored)
    # Then the complete import metadata and raw source survive without evidence references.
    assert read_backup(restored) == original
    payload = (restore_settings.data_dir / "evidence" / approved.source_sha256).read_bytes()
    assert payload == b64decode(original.files[approved.source_sha256])


async def test_identity_constraint_failure_rolls_back_the_workspace_and_imports(
    approved_backup: Path,
    restore_settings: Settings,
) -> None:
    # Given duplicate identities that fail only when the transaction flushes.
    original = read_backup(approved_backup)
    identity = original.external_identities[0]
    rewrite(
        approved_backup, original.model_copy(update={"external_identities": [identity, identity]})
    )
    # When / Then
    with pytest.raises(IntegrityError):
        await import_backup(restore_settings, approved_backup)
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            for model in (WorkspaceMetaRow, ImportBatchRow, ExternalIdentityRow):
                assert list(await session.scalars(select(model))) == []
    finally:
        await database.close()
