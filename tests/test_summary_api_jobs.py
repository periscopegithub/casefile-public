from datetime import timedelta
from typing import Final
from uuid import uuid4

import anyio
import httpx
import org_fixture
import pytest
from sqlalchemy import func, select
from test_dataset_support import role, workspace
from test_summary_api_support import (
    SUMMARIES,
    SummaryFixture,
    queue_summary,
    review_summary,
    summary_fixture,
)

from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.jobs import claim_job
from harbor.summary_contracts import Summary, SummaryVersion
from harbor.summary_run_contracts import PreviewSummary, SummaryRun
from harbor.worker import process_job, run_worker

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]


async def test_one_preview_is_active_per_summary(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a queued preview of one summary and a second summary over the same input
    fixture = await summary_fixture(client, settings)
    first = await queue_summary(client, fixture)
    response = await client.post(
        SUMMARIES, json={"name": "Other counts", "request_id": str(uuid4())}
    )
    assert response.status_code == 201, response.text
    other = Summary.model_validate(response.json())
    response = await client.post(
        f"{SUMMARIES}/{other.id}/versions",
        json={
            **fixture.definition.model_dump(
                mode="json", include={"dataset_id", "group_by", "measures"}
            ),
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    second = SummaryFixture(other, SummaryVersion.model_validate(response.json()), fixture.revision)
    endpoint = f"{SUMMARIES}/{fixture.summary.id}/runs"

    def another_preview() -> dict[str, object]:
        return {
            **first.model_dump(mode="json", include=set(PreviewSummary.model_fields)),
            "request_id": str(uuid4()),
        }

    # When the same summary is previewed again, the first request is retried and the other
    # summary is previewed
    refused = await client.post(endpoint, json=another_preview())
    replay = await client.post(
        endpoint, json=first.model_dump(mode="json", include=set(PreviewSummary.model_fields))
    )
    accepted = await queue_summary(client, second)

    # Then only the new preview of the same summary is refused
    assert refused.status_code == 409, refused.text
    assert refused.json() == {"detail": "A preview is already running for this summary"}
    assert replay.status_code == 202, replay.text
    assert replay.json()["id"] == first.id
    assert accepted.summary_id == other.id and accepted.status == "queued"

    # When the worker claims the first preview, then a new one is still refused
    database = Database(settings)
    try:
        claimed = await claim_job(database.sessions, settings)
        assert claimed and claimed.id == first.job_id
        running = await client.post(endpoint, json=another_preview())
        assert running.status_code == 409, running.text
        assert running.json() == {"detail": "A preview is already running for this summary"}

        # When the first preview finishes, then the summary can be previewed again
        await process_job(database, settings, claimed)
        after = await client.post(endpoint, json=another_preview())
        assert after.status_code == 202, after.text
        async with database.sessions() as session:
            jobs = await session.scalar(
                select(func.count()).select_from(JobRow).where(JobRow.kind == "summary_preview")
            )
        assert jobs == 3
    finally:
        await database.close()


async def test_parallel_previews_of_one_summary_have_one_winner(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a summary with an approved input and no preview yet
    fixture = await summary_fixture(client, settings)
    version = (await workspace(client)).meta.version
    statuses: list[int] = []

    async def preview() -> None:
        request = PreviewSummary(
            definition_version=fixture.definition.version,
            input_revision_id=fixture.revision.id,
            expected_version=version,
            request_id=uuid4(),
        )
        response = await client.post(
            f"{SUMMARIES}/{fixture.summary.id}/runs", json=request.model_dump(mode="json")
        )
        statuses.append(response.status_code)

    # When two previews are requested at the same time
    async with anyio.create_task_group() as group:
        group.start_soon(preview)
        group.start_soon(preview)

    # Then one is queued and the other is refused
    assert sorted(statuses) == [202, 409]


async def test_summary_cancel_prevents_worker_completion(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    value = await queue_summary(client, fixture)
    database = Database(settings)
    try:
        claimed = await claim_job(database.sessions, settings)
        assert claimed and claimed.id == value.job_id
        response = await client.post(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}/cancel")
        assert response.status_code == 200 and response.json()["status"] == "cancelled"
        await process_job(database, settings, claimed)
        response = await client.get(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}")
        assert response.json()["status"] == "cancelled" and response.json()["result"] is None
    finally:
        await database.close()


async def test_summary_worker_rechecks_revoked_role(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    value = await queue_summary(client, await summary_fixture(client, settings))
    await role(settings, "viewer")
    await run_worker(settings, once=True)
    await role(settings, "reviewer")
    response = await client.get(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}")
    result = SummaryRun.model_validate(response.json())
    assert result.status == "blocked" and result.errors and result.result is None


async def test_summary_worker_recovers_lease_and_fences_old_attempt(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    value = await queue_summary(client, await summary_fixture(client, settings))
    database = Database(settings)
    try:
        original = await claim_job(database.sessions, settings)
        assert original and original.id == value.job_id
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, value.job_id)
            assert job
            job.lease_until = now() - timedelta(seconds=1)
        recovered = await claim_job(database.sessions, settings)
        assert recovered and recovered.lease_token != original.lease_token
        await process_job(database, settings, original)
        response = await client.get(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}")
        assert response.json()["status"] == "running" and response.json()["result"] is None
        await process_job(database, settings, recovered)
        response = await client.get(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}")
        assert response.json()["status"] == "ready" and response.json()["result"]["input_rows"] == 2
    finally:
        await database.close()


async def test_summary_exhausted_lease_is_failed(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    value = await queue_summary(client, await summary_fixture(client, settings))
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, value.job_id)
            assert job
            job.status = "running"
            job.lease_until = now() - timedelta(seconds=1)
            job.attempts = settings.job_max_attempts
        assert await claim_job(database.sessions, settings) is None
        response = await client.get(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}")
        result = SummaryRun.model_validate(response.json())
        assert result.status == "failed" and result.errors and result.result is None
    finally:
        await database.close()


async def test_summary_calculation_error_blocks_preview_and_allows_reject(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    response = await client.post(
        f"{SUMMARIES}/{fixture.summary.id}/versions",
        json={
            "dataset_id": fixture.definition.dataset_id,
            "group_by": ["unknown_property"],
            "measures": [{"op": "count", "name": "Rows"}],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201
    invalid = SummaryFixture(
        fixture.summary, SummaryVersion.model_validate(response.json()), fixture.revision
    )
    value = await queue_summary(client, invalid)
    await run_worker(settings, once=True)
    response = await client.get(f"{SUMMARIES}/{value.summary_id}/runs/{value.id}")
    blocked = SummaryRun.model_validate(response.json())
    assert blocked.status == "blocked" and blocked.errors and blocked.result is None
    before = await workspace(client)
    endpoint = f"{SUMMARIES}/{value.summary_id}/runs/{value.id}"
    request = review_summary(blocked).model_dump(mode="json")
    assert (
        await client.post(endpoint + "/approve", json=request, headers=org_fixture.APPROVER_HEADERS)
    ).status_code == 409
    response = await client.post(
        endpoint + "/reject", json=request, headers=org_fixture.APPROVER_HEADERS
    )
    assert response.status_code == 200 and response.json()["status"] == "rejected"
    after = await workspace(client)
    assert after.meta.version == before.meta.version
    assert after.ontology == before.ontology
