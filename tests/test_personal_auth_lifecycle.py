from urllib.parse import parse_qs

import anyio
import pytest
from test_personal_auth_support import Environment
from test_personal_auth_support import env as env

from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import TOKEN_URL, ErrorCode, PersonalAuthError, SavedState

pytestmark = pytest.mark.anyio


async def test_status_persists_initial_generation_once_and_never_rewrites_existing_state(
    env: Environment,
) -> None:
    initial = await env.manager.status()
    assert env.store.writes == 1
    for _ in range(10):
        assert (await env.manager.status()).generation == initial.generation
    assert env.store.writes == 1
    await env.connect()
    writes_after_connection = env.store.writes
    for _ in range(10):
        assert (await env.manager.status()).connected
    assert env.store.writes == writes_after_connection


async def test_catalog_preserves_order_and_filters_visibility(env: Environment) -> None:
    await env.connect()
    catalog = await env.manager.models()
    assert [model.slug for model in catalog] == ["model-b", "model-a"]
    assert catalog[0].display_name == "Model B"


async def test_selected_model_is_unavailable_until_completed_test(env: Environment) -> None:
    await env.connect()
    connected = await env.manager.status()
    selected = await env.manager.select_model("model-b")
    assert not selected.ready
    tested = await env.manager.test()
    assert tested.ready and tested.model == "model-b"
    assert tested.last_test_usage is not None and tested.last_test_usage.total_tokens == 5
    assert tested.generation == selected.generation != connected.generation
    again = PersonalConnection(env.path, "owner", store=env.store, http=env.http)
    assert (await again.status()).ready
    changed = await env.manager.select_model("model-a")
    assert not changed.ready and changed.generation != tested.generation
    assert changed.last_test_usage is None
    with pytest.raises(PersonalAuthError) as error:
        await env.manager.access_token(tested.generation)
    assert error.value.code == ErrorCode.SESSION_CHANGED


async def test_failed_test_revokes_previous_readiness(env: Environment) -> None:
    await env.connect()
    await env.manager.select_model("model-a")
    await env.manager.test()
    env.stream = b'data: {"type":"response.incomplete"}\n\n'
    with pytest.raises(PersonalAuthError):
        await env.manager.test()
    assert not (await env.manager.status()).ready


async def test_hidden_or_invented_model_cannot_be_selected(env: Environment) -> None:
    await env.connect()
    with pytest.raises(PersonalAuthError) as error:
        await env.manager.select_model("hidden")
    assert error.value.code == ErrorCode.MODEL_UNAVAILABLE


async def test_expired_token_refreshes_with_saved_client_and_rotates_secrets(
    env: Environment,
) -> None:
    await env.connect()
    before = await env.manager.status()
    env.now += 3590
    token = await env.manager.access_token(before.generation)
    assert token.get_secret_value() == "access-secret-1"
    assert "access-secret" not in repr(token)
    refresh = [r for r in env.requests if str(r.url) == TOKEN_URL][-1]
    params = parse_qs(refresh.content.decode())
    assert params["refresh_token"] == ["refresh-secret-0"]
    assert params["client_id"] == ["oaiapp_test"]
    assert "scope" not in params
    saved = SavedState.model_validate_json(next(iter(env.store.values.values())))
    assert saved.credentials is not None
    assert saved.credentials.refresh_token.get_secret_value() == "refresh-secret-1"
    assert (await env.manager.status()).generation == before.generation


async def test_concurrent_managers_refresh_once(env: Environment) -> None:
    await env.connect()
    env.now += 3601
    peer = PersonalConnection(
        env.path, "owner", store=env.store, http=env.http, clock=lambda: env.now
    )
    tokens: list[str] = []

    async def access(manager: PersonalConnection) -> None:
        tokens.append((await manager.access_token()).get_secret_value())

    async with anyio.create_task_group() as group:
        group.start_soon(access, env.manager)
        group.start_soon(access, peer)
    assert tokens == ["access-secret-1", "access-secret-1"]
    assert env.refreshes == 1


async def test_refresh_failure_clears_unusable_credential(env: Environment) -> None:
    await env.connect()
    before = await env.manager.status()
    env.now += 3601
    env.token_status = 400
    with pytest.raises(PersonalAuthError) as error:
        await env.manager.access_token()
    assert error.value.code == ErrorCode.REAUTH_REQUIRED
    after = await env.manager.status()
    assert not after.connected and after.generation != before.generation
    assert after.client_id == before.client_id


@pytest.mark.parametrize("remote_status", [200, 503])
async def test_disconnect_clears_tokens_and_preserves_registration(
    env: Environment,
    remote_status: int,
) -> None:
    await env.connect()
    before = await env.manager.status()
    env.revocation_status = remote_status
    result = await env.manager.disconnect()
    assert not result.connected and not result.ready
    assert result.generation != before.generation
    assert result.remote_revoked == (remote_status == 200)
    assert result.host_id == before.host_id
    assert result.client_id == before.client_id
    assert "access-secret" not in next(iter(env.store.values.values()))
    params = await env.begin()
    assert params["client_id"] == ["oaiapp_test"]
    assert "id_token_hint" not in params
