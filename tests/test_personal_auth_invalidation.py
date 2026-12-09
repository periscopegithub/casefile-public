import anyio
import httpx
import pytest
from test_personal_auth_support import Environment
from test_personal_auth_support import env as env

from harbor.personal_auth_types import RESOURCE, ErrorCode, PersonalAuthError

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "reason",
    [
        ErrorCode.USAGE_LIMIT_EXCEEDED,
        ErrorCode.USAGE_UNAVAILABLE,
        ErrorCode.RATE_LIMITED,
        ErrorCode.REQUEST_FAILED,
    ],
)
async def test_invalidation_requires_retest_but_preserves_credentials(
    env: Environment,
    reason: ErrorCode,
) -> None:
    await env.connect()
    await env.manager.select_model("model-a")
    before = await env.manager.test()
    secret = await env.manager.access_token()
    after = await env.manager.invalidate(before.generation, reason)
    assert after.connected and not after.ready
    assert after.tested_model is None and after.last_test_usage is None
    assert after.generation != before.generation
    assert await env.manager.access_token() == secret
    with pytest.raises(PersonalAuthError) as error:
        await env.manager.access_token(before.generation)
    assert error.value.code == ErrorCode.SESSION_CHANGED
    assert (await env.manager.test()).ready


async def test_auth_invalidation_requires_reconnect(env: Environment) -> None:
    await env.connect()
    before = await env.manager.status()
    after = await env.manager.invalidate(before.generation, ErrorCode.REAUTH_REQUIRED)
    assert not after.connected and not after.ready
    assert after.client_id == before.client_id and after.subject == before.subject
    assert after.generation != before.generation
    assert "access-secret" not in next(iter(env.store.values.values()))
    with pytest.raises(PersonalAuthError) as error:
        await env.manager.access_token()
    assert error.value.code == ErrorCode.NOT_CONNECTED


async def test_stale_failure_cannot_invalidate_new_generation(env: Environment) -> None:
    await env.connect()
    old = await env.manager.status()
    await env.manager.select_model("model-a")
    current = await env.manager.test()
    writes = env.store.writes
    result = await env.manager.invalidate(old.generation, ErrorCode.REAUTH_REQUIRED)
    assert result == current
    assert env.store.writes == writes


async def test_invalidation_prevents_inflight_test_restoring_readiness(env: Environment) -> None:
    await env.connect()
    selected = await env.manager.select_model("model-a")
    started, release = anyio.Event(), anyio.Event()
    errors: list[ErrorCode] = []

    async def respond(request: httpx.Request) -> httpx.Response:
        if str(request.url) == RESOURCE + "/responses":
            started.set()
            await release.wait()
        return await env.handle(request)

    async def test_connection() -> None:
        try:
            await env.manager.test()
        except PersonalAuthError as error:
            errors.append(error.code)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        env.manager.transport.http.http = client
        async with anyio.create_task_group() as group:
            group.start_soon(test_connection)
            await started.wait()
            await env.manager.invalidate(selected.generation, ErrorCode.USAGE_LIMIT_EXCEEDED)
            release.set()
    assert errors == [ErrorCode.SESSION_CHANGED]
    assert not (await env.manager.status()).ready
