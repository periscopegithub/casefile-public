import anyio
import httpx
import pytest
from test_personal_auth_support import Environment
from test_personal_auth_support import env as env

from harbor.personal_auth_types import RESOURCE, ErrorCode, PersonalAuthError

pytestmark = pytest.mark.anyio


async def test_disconnect_while_test_is_in_flight_cannot_restore_readiness(
    env: Environment,
) -> None:
    await env.connect()
    await env.manager.select_model("model-a")
    started = anyio.Event()
    release = anyio.Event()
    errors: list[ErrorCode] = []

    async def respond(request: httpx.Request) -> httpx.Response:
        if str(request.url) == RESOURCE + "/responses":
            started.set()
            await release.wait()
        return await env.handle(request)

    async def run_test() -> None:
        try:
            await env.manager.test()
        except PersonalAuthError as error:
            errors.append(error.code)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        env.manager.transport.http.http = client
        async with anyio.create_task_group() as group:
            group.start_soon(run_test)
            await started.wait()
            await env.manager.disconnect()
            release.set()
    assert errors == [ErrorCode.SESSION_CHANGED]
    assert not (await env.manager.status()).ready


async def test_restore_during_completed_test_blocks_readiness(env: Environment) -> None:
    await env.connect()
    await env.manager.select_model("model-a")

    async def respond(request: httpx.Request) -> httpx.Response:
        (env.path / "personal-reconnect-required").touch()
        return await env.handle(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        env.manager.transport.http.http = client
        with pytest.raises(PersonalAuthError) as error:
            await env.manager.test()
    assert error.value.code == ErrorCode.RECONNECT_REQUIRED
    assert not (await env.manager.status()).ready
