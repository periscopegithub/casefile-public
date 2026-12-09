from pathlib import Path
from uuid import uuid4

import pytest
from admin_test_support import AdminHarness
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session
from test_plugin_eligibility_cache import release_settings

from harbor import org_store
from harbor.admin_test_contracts import AdminTestPayload, StartAdminTest
from harbor.admin_test_queue import AdminTestQueue
from harbor.auth import Identity
from harbor.database import JobRow
from harbor.jobs import claim_job
from harbor.personal_auth_types import SavedState
from harbor.worker import process_job

pytest_plugins = ["admin_test_support"]
pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("worker_profile", ["preproduction", "local"])
async def test_console_queue_adopted_only_by_same_environment_worker(
    admin_harness: AdminHarness,
    worker_profile: str,
    tmp_path: Path,
) -> None:
    harness = admin_harness
    console = release_settings(harness.settings, tmp_path).model_copy(
        update={
            "deployment_profile": "preproduction_console",
            "auth_mode": "supabase",
            "preproduction_admin_ids": ("console-admin",),
            "preproduction_user_ids": ("console-admin",),
        }
    )
    async with harness.database.sessions.begin() as session:
        await org_store.create_user(
            session,
            "local-developer",
            staff_id="console-admin",
            display_name="Console admin",
            team_id="T0001",
        )
    queued = await AdminTestQueue(harness.database, console, harness.env.manager).enqueue(
        Identity(id="console-admin"),
        StartAdminTest(
            expected_generation=(await harness.env.manager.status()).generation,
            idempotency_key=str(uuid4()),
        ),
    )
    pin = AdminTestPayload.model_validate_json(queued.payload_json)
    assert pin.deployment_profile == "preproduction"
    worker = console.model_copy(
        update={
            "deployment_profile": worker_profile,
            "auth_mode": "supabase" if worker_profile == "preproduction" else "development",
            "ai_admin_ids": "console-admin",
        }
    )
    claimed = await claim_job(harness.database.sessions, worker)
    assert claimed
    await process_job(harness.database, worker, claimed)
    async with harness.database.sessions() as session:
        job = await session.get(JobRow, queued.id)
        assert job and job.status == (
            "completed" if worker_profile == "preproduction" else "failed"
        )
    assert (await harness.env.manager.status()).ready == (worker_profile == "preproduction")
    assert harness.dispatches() == (1 if worker_profile == "preproduction" else 0)


async def test_database_commit_failure_invalidates_written_readiness(
    admin_harness: AdminHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = admin_harness
    queued = await harness.enqueue()
    generation = (await harness.env.manager.status()).generation
    original_save = harness.env.manager.repository.save
    fail_commit = False
    failures: list[str] = []

    async def save(state: SavedState) -> None:
        nonlocal fail_commit
        await original_save(state)
        if state.tested_model is not None:
            fail_commit = True

    def reject_commit(session: Session) -> None:
        nonlocal fail_commit
        if fail_commit:
            fail_commit = False
            failures.append("commit")
            raise OperationalError("COMMIT", None, RuntimeError("synthetic commit failure"))

    monkeypatch.setattr(harness.env.manager.repository, "save", save)
    event.listen(Session, "before_commit", reject_commit)
    try:
        await harness.run()
    finally:
        event.remove(Session, "before_commit", reject_commit)
    assert failures == ["commit"]
    status = await harness.env.manager.status()
    assert not status.ready and status.generation != generation
    assert (await harness.status(queued.id)).status == "failed"
    assert harness.dispatches() == 1
    assert await claim_job(harness.database.sessions, harness.settings) is None
