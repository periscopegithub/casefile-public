from datetime import timedelta
from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_dataset_support import (
    PREFIX,
    approve,
    create_people,
    decision,
    finish_preview,
    queue,
    role,
    workspace,
)

from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.dataset_contracts import DatasetRevision
from harbor.dataset_parser import DatasetError
from harbor.jobs import claim_job
from harbor.schemas import Workspace, graph_entities
from harbor.worker import process_job, run_worker

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]


async def test_cancel_and_revoked_role_leave_no_workspace_evidence(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    revision = await queue(client, fixture)
    endpoint = f"{PREFIX}/{fixture.dataset.id}/revisions/{revision.id}"
    response = await client.post(endpoint + "/cancel")
    assert response.status_code == 200 and response.json()["status"] == "cancelled"
    await run_worker(settings, once=True)
    assert (await workspace(client)).evidence == []
    second = await queue(client, fixture)
    await role(settings, "viewer")
    await run_worker(settings, once=True)
    await role(settings, "reviewer")
    result = (await client.get(f"{PREFIX}/{fixture.dataset.id}/revisions/{second.id}")).json()
    assert result["status"] == "failed"
    assert (await workspace(client)).evidence == []


async def test_expired_preview_is_recovered_and_old_worker_fenced(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    revision = await queue(client, fixture)
    database = Database(settings)
    try:
        first = await claim_job(database.sessions, settings)
        assert first and first.kind == "dataset_preview"
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, first.id)
            assert job
            job.lease_until = now() - timedelta(seconds=1)
        second = await claim_job(database.sessions, settings)
        assert second and second.lease_token != first.lease_token
        await process_job(database, settings, first)
        endpoint = f"{PREFIX}/{fixture.dataset.id}/revisions/{revision.id}"
        assert (await client.get(endpoint)).json()["status"] == "running"
        await process_job(database, settings, second)
        ready = DatasetRevision.model_validate((await client.get(endpoint)).json())
        assert ready.status == "ready"
        await approve(client, ready)
        assert len(graph_entities((await workspace(client)).ontology)) == 2
    finally:
        await database.close()


async def test_stale_preview_rejected_after_another_dataset_approval(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    first = await create_people(client)
    second = await create_people(client)
    stale = await finish_preview(client, settings, first)
    await approve(client, await finish_preview(client, settings, second))
    response = await client.post(
        f"{PREFIX}/{first.dataset.id}/revisions/{stale.id}/approve",
        json=decision(stale).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409
    before = await workspace(client)
    fresh = await finish_preview(client, settings, first)
    assert fresh.expected_version == before.meta.version and fresh.id != stale.id


async def test_database_failure_rolls_back_records_identities_audit_and_decision(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from harbor import dataset_review

    fixture = await create_people(client)
    preview = await finish_preview(client, settings, fixture)
    before = await workspace(client)
    actual_save = dataset_review.save_workspace

    async def fail_after_save(session: AsyncSession, value: Workspace) -> None:
        await actual_save(session, value)
        raise DatasetError("Injected transaction failure")

    monkeypatch.setattr(dataset_review, "save_workspace", fail_after_save)
    endpoint = f"{PREFIX}/{fixture.dataset.id}/revisions/{preview.id}"
    response = await client.post(
        endpoint + "/approve",
        json=decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 422
    assert await workspace(client) == before
    assert (await client.get(f"{PREFIX}/{fixture.dataset.id}/history")).json() == []
    assert (await client.get(endpoint)).json()["status"] == "ready"
    monkeypatch.setattr(dataset_review, "save_workspace", actual_save)
    await approve(client, preview)
    assert len(graph_entities((await workspace(client)).ontology)) == 2


async def test_changed_request_id_payload_is_rejected(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    request = {
        "upload_id": fixture.upload.id,
        "mapping_version": fixture.mapping.version,
        "expected_version": 1,
        "request_id": str(uuid4()),
    }
    endpoint = f"{PREFIX}/{fixture.dataset.id}/previews"
    first = await client.post(endpoint, json=request)
    assert first.status_code == 202
    assert (await client.post(endpoint, json=request)).json()["id"] == first.json()["id"]
    assert (await client.post(endpoint, json={**request, "expected_version": 2})).status_code == 409
