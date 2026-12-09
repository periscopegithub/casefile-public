from pathlib import Path
from typing import Final

import httpx
import pytest
from test_preproduction_gate import SECRET, preproduction

from harbor.config import Settings
from harbor.main import create_app


def on_test_schema(remote: Settings, local: Settings) -> Settings:
    # model_copy skips validation, which accepts only casefile_preproduction databases.
    return remote.model_copy(
        update={"database_url": local.database_url, "database_schema": local.database_schema}
    )


@pytest.mark.anyio
async def test_remote_config_requires_proxy_and_is_never_cached(
    tmp_path: Path, settings: Settings
) -> None:
    settings = on_test_schema(preproduction(tmp_path), settings)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1234)),
            base_url="http://127.0.0.1:61800",
        ) as client:
            denied = await client.get("/api/config")
            assert denied.status_code == 403
            response = await client.get(
                "/api/config",
                headers={
                    "Origin": settings.preproduction_origin,
                    "X-Origin-Secret": SECRET,
                },
            )
            assert response.status_code == 200
            assert response.json()["deployment_profile"] == "preproduction"
            assert response.headers["Cache-Control"] == "private, no-store"
            assert SECRET not in response.text
            assert denied.headers["Vercel-CDN-Cache-Control"] == "no-store"


SIGN_IN_AND_SYNC_TEST: Final = frozenset(
    {"/api/personal-ai/connect", "/api/personal-ai/callback", "/api/personal-ai/test"}
)


def served_paths(settings: Settings) -> set[str]:
    return set(create_app(settings).openapi()["paths"])


@pytest.mark.anyio
async def test_remote_app_does_not_mount_oauth_or_sync_test(
    tmp_path: Path, settings: Settings
) -> None:
    # Given the paths the pre-production app and a local app serve, included routers' too
    remote = served_paths(on_test_schema(preproduction(tmp_path), settings))
    local = served_paths(settings)

    # Then the provider sign-in and the synchronous test are absent from the pre-production app
    assert sorted(SIGN_IN_AND_SYNC_TEST & remote) == []

    # And the local app serves all three, so the walk would have seen them
    assert sorted(SIGN_IN_AND_SYNC_TEST - local) == []

    # And the walk sees the routes the pre-production app keeps from the same routers
    assert {"/api/personal-ai/status", "/api/personal-ai/tests"} <= remote


@pytest.mark.anyio
async def test_console_rejects_data_routes_and_proxy_headers(
    tmp_path: Path, settings: Settings
) -> None:
    settings = on_test_schema(
        preproduction(tmp_path, deployment_profile="preproduction_console"), settings
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1234)),
            base_url=settings.preproduction_console_origin,
        ) as client:
            denied = await client.get("/api/workspace")
            assert denied.status_code == 404
            response = await client.get("/api/config", headers={"X-Forwarded-For": "127.0.0.1"})
            assert response.status_code == 403
            response = await client.get("/api/config")
            assert response.status_code == 200
            assert response.json()["deployment_profile"] == "preproduction_console"


@pytest.mark.anyio
async def test_mismatched_release_cannot_write(tmp_path: Path, settings: Settings) -> None:
    settings = on_test_schema(preproduction(tmp_path), settings)
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1234)),
            base_url="http://127.0.0.1:61800",
            headers={"Origin": settings.preproduction_origin, "X-Origin-Secret": SECRET},
        ) as client:
            for headers in ({}, {"X-Casefile-Release": "b" * 64}):
                response = await client.post("/api/personal-ai/tests", headers=headers)
                assert response.status_code == 409
                assert "Maintenance" in response.json()["detail"]
            response = await client.post(
                "/api/personal-ai/tests",
                headers={"X-Casefile-Release": settings.preproduction_release_id},
            )
            assert response.status_code == 401
