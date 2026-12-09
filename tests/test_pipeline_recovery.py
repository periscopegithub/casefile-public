from datetime import timedelta
from uuid import uuid4

import httpx
import org_fixture
import pytest
from pipeline_support import PipelineFixture, pipeline_decision, pipeline_people, pipeline_preview
from sqlalchemy.ext.asyncio import AsyncSession
from test_dataset_support import PREFIX, role, workspace

from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.dataset_contracts import DatasetRevision, PreviewRequest
from harbor.jobs import claim_job
from harbor.pipeline_contracts import PipelineRef
from harbor.schemas import Workspace
from harbor.worker import process_job, run_worker

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]


async def enqueue(client: httpx.AsyncClient, fixture: PipelineFixture) -> DatasetRevision:
    request = PreviewRequest(
        upload_id=fixture.dataset.upload.id,
        mapping_version=fixture.dataset.mapping.version,
        expected_version=(await workspace(client)).meta.version,
        request_id=uuid4(),
        pipeline=PipelineRef(
            pipeline_id=fixture.pipeline.pipeline_id, version=fixture.pipeline.version
        ),
    )
    url = f"{PREFIX}/{fixture.dataset.dataset.id}/previews"
    response = await client.post(url, json=request.model_dump(mode="json"))
    assert response.status_code == 202, response.text
    assert (await client.post(url, json=request.model_dump(mode="json"))).json() == response.json()
    conflict = request.model_copy(update={"pipeline": None})
    assert (await client.post(url, json=conflict.model_dump(mode="json"))).status_code == 409
    return DatasetRevision.model_validate(response.json())


async def test_cancel_and_role_revocation_prevent_unpublished_work(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await pipeline_people(client)
    cancelled = await enqueue(client, fixture)
    url = f"{PREFIX}/{cancelled.dataset_id}/revisions/{cancelled.id}"
    assert (await client.post(url + "/cancel")).json()["status"] == "cancelled"
    await run_worker(settings, once=True)
    assert (await client.get(url)).json()["status"] == "cancelled"
    revoked = await enqueue(client, fixture)
    await role(settings, "viewer")
    await run_worker(settings, once=True)
    assert (
        await client.get(f"{PREFIX}/{revoked.dataset_id}/revisions/{revoked.id}")
    ).status_code == 403
    await role(settings, "reviewer")
    assert (await client.get(f"{PREFIX}/{revoked.dataset_id}/revisions/{revoked.id}")).json()[
        "status"
    ] == "failed"
    assert (await workspace(client)).evidence == []


async def test_interrupted_worker_recovery_and_old_lease_fencing(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await pipeline_people(client)
    revision = await enqueue(client, fixture)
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
    result = await client.get(f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}")
    assert result.json()["status"] == "ready"
    assert result.json()["pipeline_run"]["output_rows"] == 2
    assert (await workspace(client)).evidence == []


async def test_publication_database_failure_is_atomic_and_retryable(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = await pipeline_people(client)
    preview = await pipeline_preview(client, settings, fixture)
    before = await workspace(client)

    async def fail_save(session: AsyncSession, value: Workspace) -> None:
        raise RuntimeError("injected publication failure")

    endpoint = f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}"
    payload = pipeline_decision(preview).model_dump(mode="json")
    with monkeypatch.context() as patch:
        patch.setattr("harbor.dataset_review.save_workspace", fail_save)
        with pytest.raises(RuntimeError, match="injected publication failure"):
            await client.post(
                endpoint + "/approve", json=payload, headers=org_fixture.APPROVER_HEADERS
            )
    assert await workspace(client) == before
    assert (await client.get(endpoint)).json()["status"] == "ready"
    assert (await client.get(f"{PREFIX}/{preview.dataset_id}/history")).json() == []
    assert (
        await client.post(endpoint + "/approve", json=payload, headers=org_fixture.APPROVER_HEADERS)
    ).status_code == 200
