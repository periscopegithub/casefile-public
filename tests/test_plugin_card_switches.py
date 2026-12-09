from hashlib import sha256

import httpx
import pytest

from harbor.assistant.composition import baseline_scope
from harbor.assistant.runtime import assistant_for
from harbor.config import Settings
from harbor.database import Database
from harbor.main import create_app
from harbor.plugin_switch_contracts import PluginSwitchState
from harbor.plugin_switch_rows import PluginSwitchRow

pytestmark = pytest.mark.anyio


async def test_card_routes_follow_fresh_persisted_switches_without_restarting(
    settings: Settings,
) -> None:
    database = Database(settings)
    app = create_app(settings)
    scope = baseline_scope(assistant_for(settings))
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 50000)),
                base_url="http://127.0.0.1",
                headers={"Sec-Fetch-Site": "same-origin"},
            ) as client,
        ):
            path = "/api/assistant/cards/tool-search-evidence"
            original = await client.get(path)
            assert original.status_code == 200
            digest = sha256(original.content).hexdigest()
            assert (await client.get("/api/assistant/cards/tool-case-timeline")).status_code == 200

            async with database.sessions.begin() as session:
                state = PluginSwitchState(
                    scope=scope,
                    revision=1,
                    overrides={"tool-search-evidence": False, "tool-case-timeline": False},
                )
                session.add(
                    PluginSwitchRow(scope=scope, revision=1, overrides_json=state.model_dump_json())
                )

            assert (await client.get(path)).status_code == 404
            assert (await client.get(f"{path}/{digest}")).status_code == 404
            assert (await client.get("/api/assistant/cards/tool-case-timeline")).status_code == 404

            async with database.sessions.begin() as session:
                row = await session.get(PluginSwitchRow, scope)
                assert row is not None
                row.revision = 2
                row.overrides_json = PluginSwitchState(scope=scope, revision=2).model_dump_json()

            restored = await client.get(path)
            assert restored.status_code == 200
            assert restored.content == original.content
            assert restored.headers["etag"] == original.headers["etag"]
    finally:
        await database.close()
