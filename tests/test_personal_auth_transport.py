import json
from collections.abc import AsyncIterator

import httpx
import pytest
from pydantic import JsonValue, SecretStr, TypeAdapter
from test_personal_auth_support import completed_stream

from harbor.personal_auth_response import PersonalTool
from harbor.personal_auth_types import RESOURCE, ErrorCode, PersonalAuthError
from harbor.personal_transport import PersonalTransport

pytestmark = pytest.mark.anyio


class Chunks(httpx.AsyncByteStream):
    def __init__(self, parts: list[bytes], fail: bool = False):
        self.parts = parts
        self.fail = fail

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for part in self.parts:
            yield part
        if self.fail:
            raise httpx.ReadError("provider-secret")


async def test_transport_posts_fixed_contract_and_captures_output_usage() -> None:
    requests: list[httpx.Request] = []
    complete = completed_stream()

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            stream=Chunks([complete[:30], complete[30:]]),
            headers={"content-type": "text/event-stream"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await PersonalTransport(http=client).respond(
            bearer=SecretStr("access-secret"),
            model="chosen-model",
            input=[{"role": "user", "content": "Hi"}],
        )
    payload = TypeAdapter(dict[str, JsonValue]).validate_json(requests[0].content)
    assert str(requests[0].url) == RESOURCE + "/responses"
    assert requests[0].headers["authorization"] == "Bearer access-secret"
    assert payload["store"] is False and payload["stream"] is True
    assert payload["model"] == "chosen-model"
    assert result.output_text == "OK"
    assert result.usage is not None and result.usage.total_tokens == 5
    assert len(requests) == 1


async def test_transport_accepts_completed_stream_without_content_type() -> None:
    # Given: a complete event stream arrives without a Content-Type header.
    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=completed_stream())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        # When: the client validates the response body.
        result = await PersonalTransport(http=client).respond(
            bearer=SecretStr("secret"), model="chosen", input="Hi"
        )

    # Then: terminal completion, not the missing header, determines success.
    assert result.output_text == "OK"


async def test_transport_rejects_explicit_non_stream_content_type() -> None:
    # Given: a completed-looking body is explicitly labeled as JSON.
    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=completed_stream(), headers={"content-type": "application/json"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        # When: the client validates the response.
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"), model="chosen", input="Hi"
            )

    # Then: explicit incompatible media types remain rejected.
    assert error.value.code == ErrorCode.INVALID_RESPONSE


@pytest.mark.parametrize(
    ("stream", "code"),
    [
        (
            b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n',
            ErrorCode.STREAM_INTERRUPTED,
        ),
        (b"data: [DONE]\n\n", ErrorCode.STREAM_INTERRUPTED),
        (b'data: {"type":"response.failed","message":"secret"}\n\n', ErrorCode.RESPONSE_FAILED),
        (b'data: {"type":"response.incomplete"}\n\n', ErrorCode.RESPONSE_INCOMPLETE),
        (b'data: {"type":"error","message":"secret"}\n\n', ErrorCode.RESPONSE_FAILED),
        (b"data: secret-invalid-json\n\n", ErrorCode.INVALID_RESPONSE),
        (b'data: {"type":"response.completed"}\n\n', ErrorCode.INVALID_RESPONSE),
    ],
)
async def test_transport_rejects_noncompletion_without_retry(
    stream: bytes, code: ErrorCode
) -> None:
    calls: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, content=stream, headers={"content-type": "text/event-stream"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input="Hi",
            )
    assert error.value.code == code and "secret" not in str(error.value)
    assert len(calls) == 1


async def test_transport_bounds_stream_bytes_including_comments() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=b":" + b"x" * 101, headers={"content-type": "text/event-stream"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client, max_response_bytes=100).respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input="Hi",
            )
    assert error.value.code == ErrorCode.RESPONSE_TOO_LARGE


async def test_transport_sanitizes_midstream_connection_error() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=Chunks([b": keepalive\n\n"], fail=True),
            headers={"content-type": "text/event-stream"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input="Hi",
            )
    assert error.value.code == ErrorCode.STREAM_INTERRUPTED
    assert error.value.__suppress_context__


async def test_tools_require_explicit_allowlist() -> None:
    tool = PersonalTool(name="read_evidence", parameters={"type": "object", "properties": {}})
    with pytest.raises(PersonalAuthError) as error:
        await PersonalTransport().respond(
            bearer=SecretStr("secret"),
            model="chosen",
            input="Hi",
            tools=[tool],
        )
    assert error.value.code == ErrorCode.TOOL_NOT_ALLOWED


async def test_allowed_function_output_is_typed() -> None:
    tool = PersonalTool(name="read_evidence", parameters={"type": "object", "properties": {}})
    output: list[JsonValue] = [
        {
            "type": "function_call",
            "name": "read_evidence",
            "call_id": "call_1",
            "arguments": "{}",
            "namespace": "harbor",
        }
    ]

    def respond(request: httpx.Request) -> httpx.Response:
        payload = TypeAdapter(dict[str, JsonValue]).validate_json(request.content)
        namespaces = TypeAdapter(list[dict[str, JsonValue]]).validate_python(payload["tools"])
        assert len(namespaces) == 1
        assert namespaces[0]["type"] == "namespace"
        assert namespaces[0]["name"] == "harbor"
        assert namespaces[0]["tools"] == [tool.model_dump(mode="json")]
        assert payload["input"] == [{"role": "user", "content": "Hi"}]
        return httpx.Response(
            200, content=completed_stream(output), headers={"content-type": "text/event-stream"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await PersonalTransport(http=client).respond(
            bearer=SecretStr("secret"),
            model="chosen",
            input="Hi",
            tools=[tool],
            allowed_tools=frozenset({"read_evidence"}),
        )
    assert result.output[0].call_id == "call_1"
    assert result.output[0].arguments == "{}"
    assert result.output[0].namespace == "harbor"


async def test_transport_requests_json_answer_and_initial_tool_call() -> None:
    tool = PersonalTool(name="read_graph", parameters={"type": "object", "properties": {}})

    def respond(request: httpx.Request) -> httpx.Response:
        payload = TypeAdapter(dict[str, JsonValue]).validate_json(request.content)
        assert payload["tool_choice"] == "required"
        assert payload["text"] == {"format": {"type": "json_object"}}
        return httpx.Response(200, content=completed_stream())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await PersonalTransport(http=client).respond(
            bearer=SecretStr("secret"),
            model="chosen",
            input="Hi",
            tools=[tool],
            allowed_tools=frozenset({"read_graph"}),
            require_tool=True,
            json_output=True,
        )
    assert result.output_text == "OK"


async def test_transport_uses_completed_output_items_when_terminal_output_is_empty() -> None:
    tool = PersonalTool(name="read_graph", parameters={"type": "object", "properties": {}})
    reasoning: JsonValue = {
        "type": "reasoning",
        "id": "reason_1",
        "encrypted_content": "opaque-state",
    }
    call: JsonValue = {
        "type": "function_call",
        "name": "read_graph",
        "namespace": "harbor",
        "call_id": "call_1",
        "arguments": "{}",
    }
    done_events = (
        {
            "type": "response.output_item.done",
            "output_index": index,
            "item": item,
        }
        for index, item in enumerate((reasoning, call))
    )
    stream = b"".join(
        f"event: response.output_item.done\ndata: {json.dumps(event)}\n\n".encode()
        for event in done_events
    ) + completed_stream([])

    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await PersonalTransport(http=client).respond(
            bearer=SecretStr("secret"),
            model="chosen",
            input="Hi",
            tools=[tool],
            allowed_tools=frozenset({"read_graph"}),
        )
    assert [item.type for item in result.output] == ["reasoning", "function_call"]
    assert result.output[1].call_id == "call_1"


async def test_transport_rejects_terminal_output_conflicting_with_done_item() -> None:
    done = {
        "type": "response.output_item.done",
        "output_index": 0,
        "item": {"type": "message", "content": [{"type": "output_text", "text": "first"}]},
    }
    stream = (
        f"event: response.output_item.done\ndata: {json.dumps(done)}\n\n".encode()
        + completed_stream(
            [{"type": "message", "content": [{"type": "output_text", "text": "second"}]}]
        )
    )

    def respond(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"), model="chosen", input="Hi"
            )
    assert error.value.code == ErrorCode.INVALID_RESPONSE


async def test_transport_forbids_tools_on_a_final_request() -> None:
    tool = PersonalTool(name="read_graph", parameters={"type": "object", "properties": {}})

    def respond(request: httpx.Request) -> httpx.Response:
        payload = TypeAdapter(dict[str, JsonValue]).validate_json(request.content)
        assert payload["tool_choice"] == "none"
        return httpx.Response(200, content=completed_stream())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        transport = PersonalTransport(http=client)
        result = await transport.respond(
            bearer=SecretStr("secret"),
            model="chosen",
            input="Hi",
            tools=[tool],
            allowed_tools=frozenset({"read_graph"}),
            forbid_tools=True,
        )
        assert result.output_text == "OK"
        with pytest.raises(PersonalAuthError) as error:
            await transport.respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input="Hi",
                tools=[tool],
                allowed_tools=frozenset({"read_graph"}),
                require_tool=True,
                forbid_tools=True,
            )
    assert error.value.code == ErrorCode.INVALID_INPUT


async def test_a_refused_request_logs_the_provider_status_without_its_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {
                    "message": "secret echo of the request",
                    "type": "invalid_request_error",
                    "param": "input[5]",
                    "code": None,
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"), model="chosen", input="Hi"
            )
    assert error.value.code == ErrorCode.REQUEST_FAILED
    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "status=400" in logged and "invalid_request_error" in logged and "input[5]" in logged
    assert "secret" not in logged


async def test_a_refusal_logs_each_provider_field_quoted_and_trimmed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "error": {
                    "type": "invalid\r\npersonal_provider.refused status=200",
                    "code": "c" * 500,
                    "param": "p" * 500,
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError):
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"), model="chosen", input="Hi"
            )
    [logged] = [record.getMessage() for record in caplog.records]
    assert "\n" not in logged and "\r" not in logged
    assert "type='invalid\\r\\npersonal_provider.refused status=200'" in logged
    assert f"code='{'c' * 100}'" in logged and "c" * 101 not in logged
    assert f"param='{'p' * 100}'" in logged and "p" * 101 not in logged


async def test_a_refusal_with_a_non_string_param_keeps_its_usage_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={
                "error": {
                    "code": "subscription_sharing_usage_limit_exceeded",
                    "param": {"path": ["input", 5]},
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"), model="chosen", input="Hi"
            )
    assert error.value.code == ErrorCode.USAGE_LIMIT_EXCEEDED
    [logged] = [record.getMessage() for record in caplog.records]
    assert "param=\"{'path': ['input', 5]}\"" in logged


async def test_a_stream_error_with_a_non_string_param_keeps_its_usage_code() -> None:
    event = {
        "type": "error",
        "error": {"code": "subscription_sharing_usage_unavailable", "param": 5},
    }

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=f"data: {json.dumps(event)}\n\n".encode(),
            headers={"content-type": "text/event-stream"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"), model="chosen", input="Hi"
            )
    assert error.value.code == ErrorCode.USAGE_UNAVAILABLE
