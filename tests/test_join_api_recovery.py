from datetime import timedelta

import httpx
import org_fixture
import pytest
from join_api_support import join_decision, join_fixture
from pipeline_support import pipeline_preview
from sqlalchemy.ext.asyncio import AsyncSession
from test_dataset_support import PREFIX, approve, create_people, finish_preview, role, workspace
from test_pipeline_recovery import enqueue

from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.jobs import claim_job
from harbor.schemas import Workspace
from harbor.worker import process_job, run_worker

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]


async def test_cancelled_and_revoked_join_jobs_do_not_publish(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    fixture = await join_fixture(client, reference)
    before = await workspace(client)
    cancelled = await enqueue(client, fixture)
    path = f"{PREFIX}/{cancelled.dataset_id}/revisions/{cancelled.id}"
    assert (await client.post(path + "/cancel")).json()["status"] == "cancelled"
    await run_worker(settings, once=True)
    assert (await client.get(path)).json()["status"] == "cancelled"
    revoked = await enqueue(client, fixture)
    await role(settings, "viewer")
    await run_worker(settings, once=True)
    await role(settings, "reviewer")
    path = f"{PREFIX}/{revoked.dataset_id}/revisions/{revoked.id}"
    assert (await client.get(path)).json()["status"] == "failed"
    after = await workspace(client)
    assert (after.meta, after.ontology, after.evidence) == (
        before.meta,
        before.ontology,
        before.evidence,
    )


async def test_join_worker_restart_preserves_pinned_manifest(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    revision = await enqueue(client, await join_fixture(client, reference))
    database = Database(settings)
    try:
        old = await claim_job(database.sessions, settings)
        assert old and old.id == revision.job_id
        async with database.sessions.begin() as session:
            row = await session.get(JobRow, old.id)
            assert row
            row.lease_until = now() - timedelta(seconds=1)
        current = await claim_job(database.sessions, settings)
        assert current and current.lease_token != old.lease_token
        await process_job(database, settings, old)
        await process_job(database, settings, current)
    finally:
        await database.close()
    result = (await client.get(f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}")).json()
    assert result["status"] == "ready"
    assert revision.reference_manifest
    assert result["reference_manifest"] == revision.reference_manifest.model_dump(mode="json")


async def test_join_publication_failure_rolls_back_and_retry_succeeds(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    preview = await pipeline_preview(client, settings, await join_fixture(client, reference))
    before = await workspace(client)
    path = f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}"
    payload = join_decision(preview).model_dump(mode="json")

    async def fail_save(session: AsyncSession, value: Workspace) -> None:
        raise RuntimeError("injected publication failure")

    with monkeypatch.context() as patch:
        patch.setattr("harbor.dataset_review.save_workspace", fail_save)
        with pytest.raises(RuntimeError, match="injected publication failure"):
            await client.post(path + "/approve", json=payload, headers=org_fixture.APPROVER_HEADERS)
    assert await workspace(client) == before
    assert (await client.get(path)).json()["status"] == "ready"
    assert (await client.get(f"{PREFIX}/{preview.dataset_id}/history")).json() == []
    assert (
        await client.post(path + "/approve", json=payload, headers=org_fixture.APPROVER_HEADERS)
    ).status_code == 200
