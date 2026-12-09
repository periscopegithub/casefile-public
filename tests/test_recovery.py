from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from hashlib import sha256

import httpx
import org_fixture
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from test_chat_backup import restore_settings as restore_settings
from test_objects import seed

from harbor.config import Settings
from harbor.database import Database, JobRow, UsageRow, now
from harbor.inference import Inference, InferenceUnavailable, RetrievalPlan
from harbor.jobs import claim_job
from harbor.main import create_app
from harbor.maintenance import MaintenanceError, export_backup, import_backup
from harbor.schemas import Run, Workspace
from harbor.store import load_workspace
from harbor.worker import process_job

pytestmark = pytest.mark.anyio
COMPLETED = "job.investigate.completed"


@asynccontextmanager
async def client_for(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {settings.development_token.get_secret_value()}"},
        ) as client:
            yield client


async def queue_search(client: httpx.AsyncClient, settings: Settings) -> str:
    await seed(client, settings)
    response = await client.post(
        "/api/runs", json={"question": "Which crates went missing?", "mode": "evidence_search"}
    )
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


async def completions(database: Database) -> int:
    async with database.sessions() as session:
        workspace = await load_workspace(session, ontology=False)
    return sum(event.operation == COMPLETED for event in workspace.audit)


async def test_schema_has_no_fallback(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            assert await session.scalar(text("SHOW search_path")) == settings.database_schema
            assert await session.scalar(text("SELECT current_schema()")) == settings.database_schema
    finally:
        await database.close()


async def test_lease_recovery_fences_old_worker(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a queued evidence search whose first lease expires after the claim
    queued = await queue_search(client, settings)
    database = Database(settings)
    try:
        first = await claim_job(database.sessions, settings)
        assert first is not None and first.id == queued
        async with database.sessions.begin() as session:
            row = await session.get(JobRow, first.id)
            assert row is not None
            row.lease_until = now() - timedelta(seconds=1)
        # When a second claim recovers it and the old worker finishes first
        second = await claim_job(database.sessions, settings)
        assert second is not None and second.id == first.id
        assert second.lease_token != first.lease_token
        await process_job(database, settings, first)
        # Then the old worker's result is fenced out and only the new lease completes the job
        async with database.sessions() as session:
            job = await session.get(JobRow, first.id)
            assert job is not None and job.status == "running"
            assert Run.model_validate_json(job.payload_json).result is None
        assert await completions(database) == 0
        await process_job(database, settings, second)
        async with database.sessions() as session:
            job = await session.get(JobRow, second.id)
            assert job is not None and job.status == "completed" and job.attempts == 2
        assert await completions(database) == 1
    finally:
        await database.close()


async def test_cancelled_job_cannot_commit(client: httpx.AsyncClient, settings: Settings) -> None:
    await queue_search(client, settings)
    database = Database(settings)
    try:
        claimed = await claim_job(database.sessions, settings)
        assert claimed is not None
        result = await client.post(f"/api/runs/{claimed.id}/cancel")
        assert result.status_code == 200, result.text
        await process_job(database, settings, claimed)
        assert await completions(database) == 0
        async with database.sessions() as session:
            job = await session.get(JobRow, claimed.id)
            assert job is not None and job.status == "cancelled"
    finally:
        await database.close()


async def test_worker_rechecks_revoked_write_role(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await queue_search(client, settings)
    database = Database(settings)
    try:
        claimed = await claim_job(database.sessions, settings)
        assert claimed is not None
        async with database.sessions.begin() as session:
            await org_fixture.revoke_member(session, "local-developer")
        await process_job(database, settings, claimed)
        assert await completions(database) == 0
        async with database.sessions() as session:
            job = await session.get(JobRow, claimed.id)
            assert job is not None and job.status == "failed"
    finally:
        await database.close()


async def test_backup_restores_exact_bytes_and_usage(
    client: httpx.AsyncClient, settings: Settings, restore_settings: Settings
) -> None:
    await seed(client, settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            session.add(UsageRow(day="2026-09-16", calls=20))
    finally:
        await database.close()
    original = Workspace.model_validate_json((await client.get("/api/workspace")).content)
    assert original.evidence
    destination = settings.data_dir / "backup.json"
    view_url = "/api/graph/views/00000000-0000-4000-8000-000000000001"
    saved_view = await client.put(
        view_url,
        json={
            "name": "Recovery view",
            "expected_version": 0,
            "state": {"nodes": [{"id": "S001", "x": 14, "y": 28, "pinned": True}]},
        },
    )
    assert saved_view.status_code == 200, saved_view.text
    await export_backup(settings, destination)
    with pytest.raises(MaintenanceError, match="empty database"):
        await import_backup(settings, destination)
    await import_backup(restore_settings, destination)
    for item in original.evidence:
        payload = (restore_settings.data_dir / "evidence" / item.file_sha256).read_bytes()
        assert sha256(payload).hexdigest() == item.file_sha256
    restored_database = Database(restore_settings)
    try:
        async with restored_database.sessions() as session:
            assert await session.scalar(select(UsageRow.calls)) == 20
    finally:
        await restored_database.close()
    async with client_for(restore_settings) as reopened:
        restored = Workspace.model_validate_json((await reopened.get("/api/workspace")).content)
        assert restored == original
        assert (await reopened.get(view_url)).json() == saved_view.json()


async def test_quota_fails_closed_without_provider_call(settings: Settings) -> None:
    config = settings.model_copy(
        update={
            "cloudflare_account_id": "test-only",
            "cloudflare_api_token": SecretStr("not-a-real-token"),
            "cloudflare_free_plan_confirmed": True,
            "daily_model_calls": 0,
        }
    )
    database = Database(settings)
    try:
        with pytest.raises(InferenceUnavailable, match="allowance exhausted"):
            await Inference(config, database.sessions).generate("question", RetrievalPlan)
    finally:
        await database.close()
