from collections.abc import AsyncIterator
from dataclasses import dataclass
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from test_personal_auth_support import Environment

from harbor.admin_test_contracts import AdminTestStatus
from harbor.admin_test_routes import create_admin_test_router
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.jobs import claim_job
from harbor.worker import process_job


@dataclass(frozen=True, slots=True)
class AdminHarness:
    settings: Settings
    database: Database
    env: Environment
    client: httpx.AsyncClient

    async def enqueue(self, key: str | None = None) -> AdminTestStatus:
        status = await self.env.manager.status()
        response = await self.client.post(
            "/api/personal-ai/tests",
            json={
                "expected_generation": status.generation,
                "idempotency_key": key or str(uuid4()),
            },
        )
        assert response.status_code == 202, response.text
        return AdminTestStatus.model_validate(response.json())

    async def status(self, operation_id: str) -> AdminTestStatus:
        response = await self.client.get(f"/api/personal-ai/tests/{operation_id}")
        assert response.status_code == 200, response.text
        return AdminTestStatus.model_validate(response.json())

    async def claim(self) -> JobRow:
        job = await claim_job(self.database.sessions, self.settings)
        assert job is not None
        return job

    async def run(self) -> None:
        await process_job(self.database, self.settings, await self.claim())

    def dispatches(self) -> int:
        return sum(request.url.path.endswith("/responses") for request in self.env.requests)


@pytest.fixture
async def admin_harness(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[AdminHarness]:
    config = settings.model_copy(update={"personal_ai_enabled": True})
    env = Environment(settings.data_dir)
    database = Database(config)
    monkeypatch.setattr("harbor.assistant.models.PersonalConnection", lambda *_: env.manager)
    app = FastAPI()
    app.include_router(create_admin_test_router(database, config, env.manager))
    try:
        async with (
            env.http,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
                base_url="http://127.0.0.1:8123",
                headers={
                    "Origin": "http://127.0.0.1:8123",
                    "Authorization": "Bearer " + config.development_token.get_secret_value(),
                },
            ) as client,
        ):
            await env.connect()
            await env.manager.select_model("model-a")
            yield AdminHarness(config, database, env, client)
    finally:
        await database.close()
