import base64
import hashlib
from pathlib import Path
from urllib.parse import parse_qs
from uuid import UUID

import pytest
from test_personal_auth_support import Environment
from test_personal_auth_support import env as env

from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import (
    CALLBACK_PATH,
    RESOURCE,
    TOKEN_URL,
    ErrorCode,
    PersonalAuthError,
    SavedState,
)

pytestmark = pytest.mark.anyio


async def test_first_authorization_uses_pkce_and_persistent_host(env: Environment) -> None:
    first = await env.begin()
    saved = SavedState.model_validate_json(next(iter(env.store.values.values())))
    assert saved.pending is not None
    verifier = saved.pending.verifier.get_secret_value()
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    assert first["code_challenge"] == [challenge]
    assert first["client_id"] == ["dynamic_agent_client"]
    assert first["agent_name_hint"] == ["Harbor Ledger"]
    assert first["resource"] == [RESOURCE]
    assert first["code_challenge_method"] == ["S256"]
    assert UUID(first["ext_agent_host_id"][0]).version == 4
    again = PersonalConnection(env.path, "owner", store=env.store, http=env.http)
    assert (await again.status()).host_id == first["ext_agent_host_id"][0]
    second = await env.begin()
    assert first["state"] != second["state"]
    assert first["nonce"] != second["nonce"]


@pytest.mark.parametrize(
    "redirect",
    [
        "https://127.0.0.1:8123/api/personal-ai/callback",
        "http://localhost:8123/api/personal-ai/callback",
        "http://127.0.0.1:8123/wrong",
        "http://127.0.0.1:8123/api/personal-ai/callback?q=1",
        "http://user@127.0.0.1:8123/api/personal-ai/callback",
        "http://127.0.0.1/api/personal-ai/callback",
    ],
)
async def test_callback_boundary_rejects_unregistered_uri(env: Environment, redirect: str) -> None:
    with pytest.raises(PersonalAuthError) as error:
        await env.manager.begin(redirect)
    assert error.value.code == ErrorCode.INVALID_CALLBACK
    assert not env.requests


async def test_callback_uses_issued_id_and_exact_redirect_once(env: Environment) -> None:
    params = await env.begin()
    result = await env.manager.complete("code-secret", params["state"][0], "oaiapp_test")
    exchanged = parse_qs(env.requests[0].content.decode())
    assert str(env.requests[0].url) == TOKEN_URL
    assert exchanged["client_id"] == ["oaiapp_test"]
    assert exchanged["redirect_uri"] == ["http://127.0.0.1:8123" + CALLBACK_PATH]
    assert exchanged["resource"] == [RESOURCE]
    assert "client_secret" not in exchanged
    assert result.connected and not result.ready
    assert result.subject == "subject-test"
    assert "secret" not in result.model_dump_json()
    assert UUID(result.generation).version == 4
    with pytest.raises(PersonalAuthError):
        await env.manager.complete("code-secret", params["state"][0], "oaiapp_test")
    assert len([r for r in env.requests if str(r.url) == TOKEN_URL]) == 1


@pytest.mark.parametrize(
    "kind", ["state", "expired", "missing-client", "bootstrap-client", "empty-code"]
)
async def test_invalid_callback_never_exchanges_code(env: Environment, kind: str) -> None:
    params = await env.begin()
    state = "wrong" if kind == "state" else params["state"][0]
    if kind == "expired":
        env.now += 601
    issued = (
        None
        if kind == "missing-client"
        else ("dynamic_agent_client" if kind == "bootstrap-client" else "oaiapp_test")
    )
    with pytest.raises(PersonalAuthError):
        await env.manager.complete("" if kind == "empty-code" else "code", state, issued)
    assert not env.requests


async def test_returning_authorization_reuses_registration(env: Environment) -> None:
    await env.connect()
    params = await env.begin()
    assert params["client_id"] == ["oaiapp_test"]
    assert "agent_name_hint" not in params
    assert "id_token_hint" not in params
    assert "login_hint" not in params
    assert (await env.manager.complete("again", params["state"][0])).connected


async def test_returning_callback_cannot_replace_client(env: Environment) -> None:
    await env.connect()
    params = await env.begin()
    before = len(env.requests)
    with pytest.raises(PersonalAuthError):
        await env.manager.complete("code", params["state"][0], "oaiapp_attacker")
    assert len(env.requests) == before
    assert (await env.manager.status()).client_id == "oaiapp_test"


async def test_scopes_do_not_allow_identity_only_connection(env: Environment) -> None:
    env.scope = "openid profile email"
    with pytest.raises(PersonalAuthError) as error:
        await env.connect()
    assert error.value.code == ErrorCode.MISSING_SCOPE
    assert not (await env.manager.status()).connected


async def test_credentials_are_data_directory_and_owner_scoped(
    env: Environment, tmp_path: Path
) -> None:
    await env.connect()
    other_owner = PersonalConnection(tmp_path, "other", store=env.store, http=env.http)
    other_dir = PersonalConnection(tmp_path / "restore", "owner", store=env.store, http=env.http)
    assert not (await other_owner.status()).connected
    assert not (await other_dir.status()).connected
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert "secret" not in path.read_text()


async def test_restore_marker_blocks_status_tokens_until_explicit_callback(
    env: Environment,
) -> None:
    await env.connect()
    await env.manager.select_model("model-b")
    await env.manager.test()
    marker = env.path / "personal-reconnect-required"
    marker.touch()
    blocked = await env.manager.status()
    assert not blocked.connected and not blocked.ready
    with pytest.raises(PersonalAuthError) as error:
        await env.manager.access_token(blocked.generation)
    assert error.value.code == ErrorCode.RECONNECT_REQUIRED
    params = await env.begin()
    await env.manager.complete("explicit", params["state"][0])
    assert not marker.exists()
    assert (await env.manager.status()).connected
    assert not (await env.manager.status()).ready
