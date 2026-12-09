from datetime import timedelta
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_personal_workflow import TestConnection, enqueue
from test_personal_workflow import connection as connection
from test_personal_workflow import personal_client as personal_client
from test_plugin_failures import ask, client_for

from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.jobs import claim_job

pytestmark = pytest.mark.anyio
INTERRUPTED = "Live AI was interrupted; no automatic retry. Submit a new turn explicitly."


def hosted(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "ai_provider": "cloudflare",
            "cloudflare_free_plan_confirmed": True,
            "cloudflare_account_id": "test-account",
            "cloudflare_api_token": SecretStr("test-token"),
        }
    )


async def claim(config: Settings) -> JobRow | None:
    database = Database(config)
    try:
        return await claim_job(database.sessions, config)
    finally:
        await database.close()


async def expire_after_claim(config: Settings, job_id: str) -> None:
    claimed = await claim(config)
    assert claimed is not None and (claimed.id, claimed.attempts) == (job_id, 1)
    database = Database(config)
    try:
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, job_id)
            assert job is not None
            job.lease_until = now() - timedelta(seconds=1)
    finally:
        await database.close()


async def interrupt(config: Settings, job_id: str) -> JobRow | None:
    await expire_after_claim(config, job_id)
    return await claim(config)


async def claim_while_locked(
    config: Settings, job_id: str, monkeypatch: pytest.MonkeyPatch
) -> JobRow | None:
    # Another transaction holds the job's row through the sweep and lets go just before the
    # final claim query, as a concurrent cancel request can.
    database = Database(config)
    try:
        async with database.sessions() as blocker:
            await blocker.execute(select(JobRow).where(JobRow.id == job_id).with_for_update())
            scalars = AsyncSession.scalars

            async def release_before_claim(
                self: AsyncSession, statement: Any, *args: Any, **kwargs: Any
            ) -> Any:
                if "LIMIT" in str(statement) and blocker.in_transaction():
                    await blocker.rollback()
                return await scalars(self, statement, *args, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(AsyncSession, "scalars", release_before_claim)
                return await claim_job(database.sessions, config)
    finally:
        await database.close()


async def stored(config: Settings, job_id: str) -> tuple[str, int, str | None]:
    database = Database(config)
    try:
        async with database.sessions() as session:
            job = await session.get(JobRow, job_id)
            assert job is not None
            return job.status, job.attempts, job.error
    finally:
        await database.close()


async def test_an_interrupted_live_turn_fails_closed_instead_of_rerunning(
    settings: Settings,
) -> None:
    config = hosted(settings)
    async with client_for(config) as client:
        _, run_id = await ask(client, "live")
        assert await interrupt(config, run_id) is None
        assert await stored(config, run_id) == ("failed", 1, INTERRUPTED)


async def test_an_interrupted_live_investigation_fails_closed_instead_of_rerunning(
    settings: Settings,
) -> None:
    config = hosted(settings)
    async with client_for(config) as client:
        sent = await client.post(
            "/api/runs",
            json={"question": "Who handled the shipment?", "mode": "live"},
        )
        assert sent.status_code == 202, sent.text
        run_id = sent.json()["id"]
        assert await interrupt(config, run_id) is None
        assert await stored(config, run_id) == ("failed", 1, INTERRUPTED)


async def test_an_interrupted_evidence_search_turn_is_still_recovered(
    settings: Settings,
) -> None:
    config = hosted(settings)
    async with client_for(config) as client:
        _, run_id = await ask(client)
        again = await interrupt(config, run_id)
        assert again is not None and (again.id, again.attempts) == (run_id, 2)


async def test_a_live_turn_whose_lease_expires_during_a_claim_is_not_reclaimed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = hosted(settings)
    async with client_for(config) as client:
        _, run_id = await ask(client, "live")
        assert await claim(config) is not None
        base = now()
        database = Database(config)
        try:
            async with database.sessions.begin() as session:
                job = await session.get(JobRow, run_id)
                assert job is not None
                job.lease_until = base + timedelta(milliseconds=1500)
            ticks = iter(range(100))
            with monkeypatch.context() as patch:
                patch.setattr("harbor.jobs.now", lambda: base + timedelta(seconds=next(ticks)))
                assert await claim_job(database.sessions, config) is None
        finally:
            await database.close()
        assert await stored(config, run_id) == ("running", 1, None)


async def test_a_live_turn_locked_during_the_sweep_is_not_reclaimed(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = hosted(settings)
    async with client_for(config) as client:
        _, run_id = await ask(client, "live")
        await expire_after_claim(config, run_id)
        assert await claim_while_locked(config, run_id, monkeypatch) is None
        assert await stored(config, run_id) == ("running", 1, None)
        assert await claim(config) is None
        assert await stored(config, run_id) == ("failed", 1, INTERRUPTED)


async def test_a_personal_turn_locked_during_the_sweep_is_not_reclaimed(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = settings.model_copy(update={"personal_ai_enabled": True})
    url, run_id, _ = await enqueue(personal_client)
    await expire_after_claim(config, run_id)
    assert await claim_while_locked(config, run_id, monkeypatch) is None
    assert (await stored(config, run_id))[:2] == ("running", 1)
    assert await claim(config) is None
    status, attempts, error = await stored(config, run_id)
    assert (status, attempts) == ("failed", 1)
    assert error is not None and error.startswith("Organisation AI was interrupted;")
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["outcome"] == "interrupted"
    assert connection.calls == 0
