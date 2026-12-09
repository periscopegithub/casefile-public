import anyio
import pytest
from admin_test_support import AdminHarness

from harbor.admin_test_contracts import AdminTestStatus
from harbor.organisation_ai import STOP_REASONS, stop_questions
from harbor.personal_auth_types import SavedState

pytest_plugins = ["admin_test_support"]
pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("change", ["model", "effort", "reconnect", "disconnect", "test"])
async def test_admin_changes_cancel_pending_tests(
    admin_harness: AdminHarness,
    change: str,
) -> None:
    job = await admin_harness.enqueue()
    await stop_questions(
        admin_harness.database, STOP_REASONS[change], "local-developer", code=change
    )
    assert (await admin_harness.status(job.id)).status == "cancelled"
    assert not (await admin_harness.env.manager.status()).ready


async def test_revocation_during_readiness_save_is_rolled_back(
    admin_harness: AdminHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = admin_harness
    job = await harness.enqueue()
    original = harness.env.manager.repository.save

    async def save(state: SavedState) -> None:
        await original(state)
        if state.tested_model is not None:
            harness.settings.ai_admin_ids = "other-admin"

    monkeypatch.setattr(harness.env.manager.repository, "save", save)
    await harness.run()
    assert not (await harness.env.manager.status()).ready
    harness.settings.ai_admin_ids = ""
    assert (await harness.status(job.id)).status == "failed"


async def test_cancel_during_save_linearizes_with_completion(
    admin_harness: AdminHarness,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    harness = admin_harness
    job = await harness.enqueue()
    saving, release, cancel_started = anyio.Event(), anyio.Event(), anyio.Event()
    results: list[AdminTestStatus] = []
    original = harness.env.manager.repository.save

    async def save(state: SavedState) -> None:
        if state.tested_model is not None:
            saving.set()
            await release.wait()
        await original(state)

    async def cancel() -> None:
        cancel_started.set()
        response = await harness.client.post(f"/api/personal-ai/tests/{job.id}/cancel")
        results.append(AdminTestStatus.model_validate(response.json()))

    monkeypatch.setattr(harness.env.manager.repository, "save", save)
    with anyio.fail_after(5):
        async with anyio.create_task_group() as group:
            group.start_soon(harness.run)
            await saving.wait()
            group.start_soon(cancel)
            await cancel_started.wait()
            release.set()
    assert [result.status for result in results] == ["completed"]
    assert (await harness.env.manager.status()).ready
