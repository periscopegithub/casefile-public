import json
from datetime import timedelta

import httpx
import pytest
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_personal_workflow import TestConnection, enqueue
from test_personal_workflow import connection as connection
from test_personal_workflow import personal_client as personal_client

from harbor.config import Settings
from harbor.database import Database, now
from harbor.jobs import claim_job
from harbor.maintenance import Backup, MaintenanceError, export_backup, import_backup
from harbor.personal_auth_types import PersonalStatus
from harbor.personal_reasoning import ReasoningConfiguration
from harbor.worker import process_job

pytestmark = pytest.mark.anyio


async def test_high_effort_is_pinned_across_dispatches_and_restores(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_status = connection.status
    original_respond = connection.respond
    requests: list[httpx.Request] = []

    async def high_status() -> PersonalStatus:
        return (await original_status()).model_copy(
            update={
                "model": "gpt-6.1-sol",
                "effort": "high",
                "time_budget_seconds": 300,
            }
        )

    async def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return await original_respond(request)

    monkeypatch.setattr(connection, "status", high_status)
    config = settings.model_copy(update={"personal_ai_enabled": True, "job_lease_seconds": 120})
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as provider:
        connection.transport.http.http = provider
        url, run_id, _ = await enqueue(personal_client)
        database = Database(config)
        try:
            before = now()
            job = await claim_job(database.sessions, config)
            assert job and job.lease_until and job.lease_until >= before + timedelta(seconds=360)
            await process_job(database, config, job)
        finally:
            await database.close()
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["outcome"] == "completed"
    assert trace["reasoning"] == ReasoningConfiguration.for_effort("high").model_dump()
    assert len(requests) == 2
    assert all(
        json.loads(request.content)["reasoning"] == {"effort": "high"} for request in requests
    )
    assert all(0 < request.extensions["timeout"]["read"] <= 300 for request in requests)
    archive = settings.data_dir / "reasoning.json"
    await export_backup(config, archive)
    snapshot = read_backup(archive)
    assert snapshot.version == 21
    with pytest.raises(MaintenanceError):
        Backup.model_validate({**snapshot.model_dump(), "version": 14})
    assert snapshot.analytical_traces[0].provider == "harbor/model-personal-chatgpt"
    with pytest.raises(MaintenanceError, match="plugin attribution requires backup format 16"):
        Backup.model_validate({**snapshot.model_dump(), "version": 15})
    await import_backup(restore_settings, archive)
    restored = settings.data_dir / "restored-reasoning.json"
    await export_backup(restore_settings, restored)
    assert read_backup(restored).analytical_traces == snapshot.analytical_traces
    assert read_backup(restored).jobs == snapshot.jobs


async def test_setting_change_after_queue_blocks_dispatch(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, _, _ = await enqueue(personal_client)
    original_status = connection.status

    async def changed_status() -> PersonalStatus:
        return (await original_status()).model_copy(update={"effort": "high"})

    monkeypatch.setattr(connection, "status", changed_status)
    config = settings.model_copy(update={"personal_ai_enabled": True})
    database = Database(config)
    try:
        job = await claim_job(database.sessions, config)
        assert job
        await process_job(database, config, job)
    finally:
        await database.close()
    assert connection.calls == 0
    assert (await personal_client.get(url)).json()["turns"][0]["run"]["status"] == "failed"
