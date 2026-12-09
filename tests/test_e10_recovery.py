from datetime import timedelta

import httpx
import org_fixture
import pytest
from e10_support import activate_policy, quality_decision
from sqlalchemy.ext.asyncio import AsyncSession
from test_dataset_support import PREFIX, create_people, finish_preview, queue, role, workspace

from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.jobs import claim_job
from harbor.schemas import Workspace
from harbor.worker import process_job, run_worker

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]


async def test_quality_worker_recovers_with_pinned_policy_and_old_lease_fencing(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client)
    policy = await activate_policy(client, fixture.dataset, "blocking")
    revision = await queue(client, fixture)
    database = Database(settings)
    try:
        old = await claim_job(database.sessions, settings)
        assert old and old.id == revision.job_id
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, old.id)
            assert job
            job.lease_until = now() - timedelta(seconds=1)
        recovered = await claim_job(database.sessions, settings)
        assert recovered and recovered.lease_token != old.lease_token
        await process_job(database, settings, old)
        await process_job(database, settings, recovered)
    finally:
        await database.close()
    response = await client.get(f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}")
    assert response.json()["status"] == "ready"
    assert response.json()["quality_report"]["policy_version"] == policy


async def test_quality_preview_cancellation_and_revocation_do_not_publish(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client)
    await activate_policy(client, fixture.dataset, "blocking")
    cancelled = await queue(client, fixture)
    path = f"{PREFIX}/{cancelled.dataset_id}/revisions/{cancelled.id}"
    assert (await client.post(path + "/cancel")).json()["status"] == "cancelled"
    await run_worker(settings, once=True)
    assert (await client.get(path)).json()["status"] == "cancelled"
    pending = await queue(client, fixture)
    await role(settings, "viewer")
    await run_worker(settings, once=True)
    await role(settings, "reviewer")
    response = await client.get(f"{PREFIX}/{pending.dataset_id}/revisions/{pending.id}")
    assert response.json()["status"] == "failed"
    assert not (await workspace(client)).evidence


async def test_quality_publication_rolls_back_audit_and_decision_on_database_failure(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = await create_people(client, b"id,name,country\n001,Ada,\n")
    await activate_policy(client, fixture.dataset, "warning")
    revision = await finish_preview(client, settings, fixture)
    before = await workspace(client)
    request = quality_decision(revision).model_dump(mode="json")
    request["acknowledged_warning_ids"] = ["country-required"]
    path = f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}"

    async def fail_save(session: AsyncSession, value: Workspace) -> None:
        raise RuntimeError("injected quality publication failure")

    with monkeypatch.context() as patch:
        patch.setattr("harbor.dataset_review.save_workspace", fail_save)
        with pytest.raises(RuntimeError, match="injected quality publication failure"):
            await client.post(path + "/approve", json=request, headers=org_fixture.APPROVER_HEADERS)
    assert await workspace(client) == before
    assert (await client.get(path)).json()["acknowledged_warning_ids"] == []
    assert (await client.get(path)).json()["status"] == "ready"
    assert (
        await client.post(path + "/approve", json=request, headers=org_fixture.APPROVER_HEADERS)
    ).status_code == 200


async def test_historical_reference_keeps_original_quality_policy(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client)
    await activate_policy(client, fixture.dataset, "blocking")
    revision = await finish_preview(client, settings, fixture)
    response = await client.post(
        f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}/approve",
        json=quality_decision(revision).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    await activate_policy(client, fixture.dataset, "warning")
    response = await client.get(f"/api/join-references/{fixture.dataset.id}/{revision.id}")
    assert response.status_code == 200, response.text
    assert response.json()["manifest"]["revision_id"] == revision.id
