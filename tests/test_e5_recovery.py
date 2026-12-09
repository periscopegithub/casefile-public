from datetime import timedelta

import httpx
import org_fixture
import pytest
from test_e5_support import (
    assert_no_model_usage,
    assert_sources,
    detail_at,
    pending_review,
    queue_turn,
    restarted_client,
    set_role,
    workspace_at,
)

from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.import_contracts import ImportBatch
from harbor.jobs import claim_job
from harbor.worker import process_job, run_worker

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_e5_support"]


async def test_restarted_worker_recovers_expired_chat_and_fences_old_worker(
    client: httpx.AsyncClient,
    settings: Settings,
    e5_ready: ImportBatch,
) -> None:
    # Given a queued noAI turn whose worker stops after claiming it.
    await set_role(settings, "investigator")
    conversation = await queue_turn(client)
    original = Database(settings)
    try:
        first = await claim_job(original.sessions, settings)
        assert first is not None and first.kind == "chat"
        async with original.sessions.begin() as session:
            row = await session.get(JobRow, first.id)
            assert row is not None
            row.lease_until = now() - timedelta(seconds=1)
    finally:
        await original.close()
    # When a fresh API instance and fresh worker reclaim the expired lease.
    async with restarted_client(settings) as restarted:
        assert (await detail_at(restarted, conversation)).turns[0].run.status == "running"
        database = Database(settings)
        try:
            second = await claim_job(database.sessions, settings)
            assert second is not None and second.id == first.id
            assert second.lease_token != first.lease_token and second.attempts == 2
            await process_job(database, settings, first)
            fenced = (await detail_at(restarted, conversation)).turns[0].run
            assert fenced.status == "running" and fenced.result is None
            await process_job(database, settings, second)
        finally:
            await database.close()
        # Then one cited result survives another restart and remains proposal-only until reviewed.
        detail = await detail_at(restarted, conversation)
        assert len(detail.turns) == 1
        workspace = await workspace_at(restarted)
        assert_sources(detail, workspace)
        assert sum(a.operation == "job.chat.completed" for a in workspace.audit) == 1
        assert workspace.tasks == [] and workspace.proposals == []
        pending = await pending_review(restarted, conversation)
    async with restarted_client(settings) as reopened:
        assert await detail_at(reopened, conversation) == detail
        assert (await workspace_at(reopened)).proposals == [pending.proposal]
        response = await reopened.post(
            f"/api/proposals/{pending.proposal.id}/review",
            json={"decision": "approved"},
            headers=org_fixture.APPROVER_HEADERS,
        )
        assert response.status_code == 200
        assert len((await workspace_at(reopened)).tasks) == 1
    await assert_no_model_usage(settings)


async def test_worker_rechecks_investigator_role_after_queueing_jade_chat(
    client: httpx.AsyncClient,
    settings: Settings,
    e5_ready: ImportBatch,
) -> None:
    # Given a turn queued by an investigator whose role is subsequently revoked.
    await set_role(settings, "investigator")
    conversation = await queue_turn(client)
    await set_role(settings, "viewer")
    # When the actual worker processes the queued job.
    await run_worker(settings, once=True)
    # Then authorization is rechecked, with no answer, proposal, task, or hosted AI usage, read
    # once the role is restored (a user without a Team reads nothing).
    await set_role(settings, "investigator")
    turn = (await detail_at(client, conversation)).turns[0]
    assert turn.run.status == "failed" and turn.run.result is None
    workspace = await workspace_at(client)
    assert workspace.tasks == [] and workspace.proposals == []
    await assert_no_model_usage(settings)
