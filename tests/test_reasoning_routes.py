from uuid import uuid4

import httpx
import pytest
from test_objects import seed
from test_personal_auth_support import Environment
from test_personal_auth_support import env as env
from test_personal_workflow import enqueue

from harbor.config import Settings
from harbor.main import create_app
from harbor.personal_auth_types import RESOURCE

pytestmark = pytest.mark.anyio


async def test_effort_route_cancels_changes_but_preserves_noop_and_guards_owner(
    settings: Settings,
    env: Environment,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == RESOURCE + "/models":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "slug": "gpt-6.1-sol",
                            "display_name": "GPT-6.1 Sol",
                            "visibility": "list",
                        }
                    ]
                },
            )
        return await env.handle(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as provider:
        env.manager.http.http = provider
        env.manager.transport.http.http = provider
        await env.connect()
        await env.manager.select_model("gpt-6.1-sol")
        monkeypatch.setattr("harbor.assistant.models.PersonalConnection", lambda *_: env.manager)
        config = settings.model_copy(update={"personal_ai_enabled": True})
        app = create_app(config)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
                base_url="http://127.0.0.1:8010",
                headers={
                    "Authorization": "Bearer " + config.development_token.get_secret_value(),
                    "Origin": "http://127.0.0.1:8010",
                },
            ) as client,
        ):
            await seed(client, config)
            tested = await client.post("/api/personal-ai/test")
            assert tested.status_code == 200 and tested.json()["ready"]
            generation = tested.json()["generation"]
            url, _, body = await enqueue(client)
            payload = {
                "model": "gpt-6.1-sol",
                "effort": "model_default",
                "expected_generation": generation,
            }
            noop = await client.post("/api/personal-ai/effort", json=payload)
            assert noop.status_code == 200 and noop.json()["ready"]
            assert (await client.get(url)).json()["turns"][0]["run"]["status"] == "queued"
            before = len([r for r in env.requests if str(r.url).endswith("/responses")])
            changed = await client.post(
                "/api/personal-ai/effort", json={**payload, "effort": "high"}
            )
            assert changed.status_code == 200 and not changed.json()["ready"]
            assert changed.json()["time_budget_seconds"] == 300
            assert (await client.get(url)).json()["turns"][0]["run"]["status"] == "cancelled"
            assert before == len([r for r in env.requests if str(r.url).endswith("/responses")])
            stale = await client.post("/api/personal-ai/effort", json=payload)
            assert stale.status_code == 503
            blocked = await client.post(url + "/turns", json={**body, "request_id": str(uuid4())})
            assert blocked.status_code == 409
            assert (await client.post("/api/personal-ai/test")).json()["ready"]
            for headers in ({"Authorization": "Bearer wrong"}, {"Origin": "https://foreign.test"}):
                denied = await client.post("/api/personal-ai/effort", json=payload, headers=headers)
                assert denied.status_code in {401, 403}
            invalid = await client.post(
                "/api/personal-ai/effort", json={**payload, "effort": "ultra"}
            )
            assert invalid.status_code == 422
