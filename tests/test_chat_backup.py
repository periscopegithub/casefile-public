from collections.abc import AsyncIterator
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Final
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select, text
from test_objects import seed

from harbor.chat_contracts import ChatTurn, Conversation, ConversationDetail
from harbor.chat_rows import ChatTurnRow, ConversationRow
from harbor.config import Settings
from harbor.database import WORKSPACE_ID, Database, WorkspaceMetaRow
from harbor.main import create_app
from harbor.maintenance import Backup, Envelope, export_backup, import_backup
from harbor.schemas import Workspace
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
BASE: Final = "/api/conversations"


def read_backup(path: Path) -> Backup:
    return Backup.model_validate_json(Envelope.model_validate_json(path.read_text()).payload)


@pytest.fixture
async def restore_settings(settings: Settings) -> AsyncIterator[Settings]:
    schema = "test_harbor_restore_" + uuid4().hex
    config = settings.model_copy(
        update={
            "database_schema": schema,
            "data_dir": settings.data_dir / "restored",
        }
    )
    database = Database(settings)
    try:
        async with database.engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        try:
            yield config
        finally:
            async with database.engine.begin() as connection:
                await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    finally:
        await database.close()


@pytest.fixture
async def history(client: httpx.AsyncClient, settings: Settings) -> ConversationDetail:
    await seed(client, settings)
    response = await client.post(BASE, json={"title": "Private shipment review"})
    assert response.status_code == 201
    conversation = Conversation.model_validate_json(response.content)
    url = f"{BASE}/{conversation.id}"
    for question, selected in [
        ("Why do quantities differ?", ["S001"]),
        ("Which evidence supports that?", ["S002", "S001"]),
    ]:
        sent = await client.post(
            f"{url}/turns",
            json={
                "question": question,
                "mode": "evidence_search",
                "selected_ids": selected,
                "request_id": str(uuid4()),
            },
        )
        assert sent.status_code == 202
        await run_worker(settings, once=True)
    detail = ConversationDetail.model_validate_json((await client.get(url)).content)
    assert len(detail.turns) == 2
    assert all(
        isinstance(turn, ChatTurn) and turn.run.status == "completed" and turn.run.result
        for turn in detail.turns
    )
    return detail


async def test_roundtrip_preserves_private_history_and_metadata(
    settings: Settings,
    restore_settings: Settings,
    history: ConversationDetail,
) -> None:
    # Given completed chat jobs and another owner's conversation without a job FK.
    database = Database(settings)
    timestamp = datetime.fromisoformat("2026-09-21T12:34:56.123456+08:00")
    try:
        async with database.sessions.begin() as session:
            session.add(
                ConversationRow(
                    id="other-private",
                    user_id="other-owner",
                    title="Other owner's history",
                    created_at=timestamp,
                    updated_at=timestamp,
                )
            )
            await session.flush()
            session.add(
                ChatTurnRow(
                    id="jobless-turn",
                    conversation_id="other-private",
                    sequence=1,
                    request_id=str(uuid4()),
                    selected_ids=["S002"],
                )
            )
    finally:
        await database.close()
    destination = settings.data_dir / "chat-backup.json"
    # When exported to disk and restored into a fresh schema.
    await export_backup(settings, destination)
    snapshot = read_backup(destination)
    assert snapshot.version == 21
    await import_backup(restore_settings, destination)
    restored_file = settings.data_dir / "restored-backup.json"
    await export_backup(restore_settings, restored_file)
    restored = read_backup(restored_file)
    # Then owners, timestamps, selection order, request IDs, and job payloads survive exactly.
    assert sorted(restored.conversations, key=lambda c: c.id) == sorted(
        snapshot.conversations,
        key=lambda c: c.id,
    )
    assert sorted(restored.chat_turns, key=lambda t: t.id) == sorted(
        snapshot.chat_turns,
        key=lambda t: t.id,
    )
    assert sorted(restored.jobs, key=lambda j: j.id) == sorted(snapshot.jobs, key=lambda j: j.id)
    assert {c.user_id for c in restored.conversations} == {"local-developer", "other-owner"}
    private = next(c for c in restored.conversations if c.id == "other-private")
    assert datetime.fromisoformat(private.created_at) == timestamp
    assert datetime.fromisoformat(private.updated_at) == timestamp
    assert any(t.selected_ids == ["S002", "S001"] for t in restored.chat_turns)
    app = create_app(restore_settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {settings.development_token.get_secret_value()}"},
        ) as client:
            response = await client.get(f"{BASE}/{history.conversation.id}")
            assert response.status_code == 200
            assert ConversationDetail.model_validate_json(response.content) == history
            listed = (await client.get(BASE)).json()
            assert [c["id"] for c in listed] == [history.conversation.id]
            assert (await client.get(f"{BASE}/other-private")).status_code == 404
            workspace = Workspace.model_validate_json((await client.get("/api/workspace")).content)
            assert workspace.runs == []
            jobs = (await client.get("/api/jobs")).json()
            assert all(job["kind"] != "chat" for job in jobs)


@pytest.mark.parametrize("version", [2, 3, 4, 5])
async def test_legacy_backup_imports_without_chat_fields(
    settings: Settings,
    restore_settings: Settings,
    version: int,
) -> None:
    # Given an older backup without the newly introduced fields.
    destination = settings.data_dir / "legacy.json"
    await export_backup(settings, destination)
    snapshot = read_backup(destination)
    payload = snapshot.model_copy(update={"version": version}).model_dump_json(
        exclude={"conversations", "chat_turns", "imports", "external_identities"},
    )
    destination.write_text(
        Envelope(payload=payload, sha256=sha256(payload.encode()).hexdigest()).model_dump_json()
    )
    # When restored into an empty schema.
    await import_backup(restore_settings, destination)
    # Then the workspace is restored with no chat metadata.
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            assert await session.get(WorkspaceMetaRow, WORKSPACE_ID) is not None
            assert list(await session.scalars(select(ConversationRow))) == []
            assert list(await session.scalars(select(ChatTurnRow))) == []
    finally:
        await database.close()


async def test_export_before_any_chat_has_empty_chat_sections(settings: Settings) -> None:
    # Given a fresh test schema with no conversations or turns.
    destination = settings.data_dir / "before-chat.json"
    # When the backup is exported.
    await export_backup(settings, destination)
    # Then it remains usable, with empty chat sections and the one workspace at inner version 21.
    snapshot = read_backup(destination)
    assert snapshot.version == 21
    assert snapshot.conversations == []
    assert snapshot.chat_turns == []
    assert len(snapshot.workspaces) == 1


@pytest.mark.parametrize("version", [1, 28])
def test_unsupported_backup_version_is_rejected(version: int) -> None:
    with pytest.raises(ValidationError):
        Backup(version=version, workspaces=[], jobs=[], files={}, model_usage={})
