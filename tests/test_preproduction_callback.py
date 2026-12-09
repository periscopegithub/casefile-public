from pathlib import Path

import anyio
import httpx
import pytest
from fastapi import HTTPException
from test_personal_auth_support import Environment
from test_preproduction_gate import preproduction
from test_preproduction_http import on_test_schema

from harbor import preproduction_oauth
from harbor.config import Settings
from harbor.main import create_app
from harbor.personal_auth_types import SavedState


@pytest.mark.anyio
@pytest.mark.parametrize(
    "field,limit", [("code", 8192), ("state", 1024), ("client_id", 512), ("error", 200)]
)
async def test_oversized_callback_never_echoes_authorization_parameters(
    tmp_path: Path, settings: Settings, field: str, limit: int
) -> None:
    settings = on_test_schema(
        preproduction(tmp_path, deployment_profile="preproduction_console"), settings
    )
    settings.personal_ai_enabled = True
    app = create_app(settings)
    secret = "private-callback-value-" + "x" * limit
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 1234)),
            base_url=settings.preproduction_console_origin,
        ) as client:
            response = await client.get("/api/personal-ai/callback", params={field: secret})
    assert response.status_code == 400
    assert "private-callback-value" not in response.text


@pytest.mark.anyio
@pytest.mark.parametrize("revoke_at", ["exchange", "save", "never"])
async def test_callback_checks_admin_before_and_after_credential_installation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, revoke_at: str
) -> None:
    settings = preproduction(tmp_path, deployment_profile="preproduction_console")
    actor = settings.preproduction_admin_ids[0]
    env = Environment(tmp_path)
    async with env.http:
        params = await env.begin()
        original_token = env.token_response
        original_save = env.manager.repository.save

        def token_response(refresh: bool) -> httpx.Response:
            if revoke_at == "exchange":
                settings.preproduction_admin_ids = ()
            return original_token(refresh)

        async def save(state: SavedState) -> None:
            await original_save(state)
            if revoke_at == "save" and state.credentials is not None:
                settings.preproduction_admin_ids = ()

        monkeypatch.setattr(env, "token_response", token_response)
        monkeypatch.setattr(env.manager.repository, "save", save)
        callback = preproduction_oauth.CallbackParameters(
            code="code-secret", state=params["state"][0], client_id="oaiapp_test"
        )
        if revoke_at == "never":
            await preproduction_oauth.complete_authorized(env.manager, settings, actor, callback)
            assert (await env.manager.status()).connected
        else:
            with pytest.raises(HTTPException) as raised:
                await preproduction_oauth.complete_authorized(
                    env.manager, settings, actor, callback
                )
            assert raised.value.status_code == 403
            assert (await env.manager.repository.load()).credentials is None
            assert not (await env.manager.status()).ready


@pytest.mark.anyio
async def test_revoked_callback_clears_credentials_even_when_request_is_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = preproduction(tmp_path, deployment_profile="preproduction_console")
    actor = settings.preproduction_admin_ids[0]
    env = Environment(tmp_path)
    async with env.http:
        params = await env.begin()
        original_save = env.manager.repository.save
        with anyio.CancelScope() as request_scope:

            async def save(state: SavedState) -> None:
                await original_save(state)
                if state.credentials is not None:
                    settings.preproduction_admin_ids = ()
                    request_scope.cancel()

            monkeypatch.setattr(env.manager.repository, "save", save)
            try:
                await preproduction_oauth.complete_authorized(
                    env.manager,
                    settings,
                    actor,
                    preproduction_oauth.CallbackParameters(
                        code="code-secret", state=params["state"][0], client_id="oaiapp_test"
                    ),
                )
            except HTTPException as error:
                assert error.status_code == 403
        assert (await env.manager.repository.load()).credentials is None
