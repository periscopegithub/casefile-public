from collections.abc import AsyncIterator

import anyio
import httpx
import pytest
from pydantic import JsonValue, SecretStr
from test_personal_auth_support import completed_stream

from harbor.personal_auth_types import ErrorCode, PersonalAuthError
from harbor.personal_transport import PersonalTransport

pytestmark = pytest.mark.anyio


class ByteChunks(httpx.AsyncByteStream):
    def __init__(self, data: bytes):
        self.data = data

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for value in self.data:
            yield bytes([value])


@pytest.mark.parametrize("separator", [b"\n", b"\r\n", b"\r"])
async def test_sse_line_endings_survive_split_chunks(separator: bytes) -> None:
    data = completed_stream().replace(b"\n", separator)

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, stream=ByteChunks(data), headers={"content-type": "text/event-stream"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await PersonalTransport(http=client).respond(
            bearer=SecretStr("secret"),
            model="chosen",
            input="Hi",
        )
    assert result.output_text == "OK"


async def test_transport_deadline_bounds_continuous_wait() -> None:
    async def respond(request: httpx.Request) -> httpx.Response:
        await anyio.sleep_forever()
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client, timeout=0.01).respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input="Hi",
            )
    assert error.value.code == ErrorCode.STREAM_INTERRUPTED


async def test_response_redirect_does_not_forward_bearer() -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"location": "https://attacker.test"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as client:
        with pytest.raises(PersonalAuthError):
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input="Hi",
            )
    assert len(requests) == 1


async def test_unrequested_function_call_is_rejected() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=completed_stream(
                [
                    {
                        "type": "function_call",
                        "name": "run_shell",
                        "call_id": "x",
                        "arguments": "{}",
                    }
                ]
            ),
            headers={"content-type": "text/event-stream"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input="Hi",
            )
    assert error.value.code == ErrorCode.TOOL_NOT_ALLOWED


@pytest.mark.parametrize(
    "payload",
    [
        {"role": "user", "content": "not-an-array"},
        [{"type": "message", "role": "system", "content": "unsupported"}],
        [42],
        None,
    ],
)
async def test_unsupported_input_is_rejected_before_network(payload: JsonValue) -> None:
    with pytest.raises(PersonalAuthError) as error:
        await PersonalTransport().respond(
            bearer=SecretStr("secret"),
            model="chosen",
            input=payload,
        )
    assert error.value.code == ErrorCode.INVALID_INPUT
