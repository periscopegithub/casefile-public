import json
import logging

import httpx
import pytest
from pydantic import JsonValue, SecretStr, TypeAdapter

from harbor.personal_auth_types import PersonalAuthError
from harbor.personal_transport import PersonalTransport

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("provider_code", "status", "expected"),
    [
        (
            "subscription_sharing_usage_limit_exceeded",
            429,
            "subscription_sharing_usage_limit_exceeded",
        ),
        ("subscription_sharing_usage_unavailable", 503, "subscription_sharing_usage_unavailable"),
        ("unknown-secret-code", 429, "rate_limited"),
        ("unknown-secret-code", 503, "request_failed"),
    ],
)
async def test_http_quota_errors_use_safe_codes_without_retry(
    provider_code: str,
    status: int,
    expected: str,
) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status,
            json={
                "error": {"code": provider_code, "message": "provider-secret-message"},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input=[],
            )
    assert error.value.code.value == expected
    assert str(error.value) == expected
    assert len(requests) == 1


@pytest.mark.parametrize(
    ("provider_code", "expected"),
    [
        ("subscription_sharing_usage_limit_exceeded", "subscription_sharing_usage_limit_exceeded"),
        ("subscription_sharing_usage_unavailable", "subscription_sharing_usage_unavailable"),
        ("unknown-secret-code", "response_failed"),
    ],
)
@pytest.mark.parametrize("shape", ["failed", "top-code", "nested-error"])
async def test_stream_quota_errors_use_safe_codes(
    provider_code: str,
    expected: str,
    shape: str,
) -> None:
    event: dict[str, JsonValue]
    if shape == "failed":
        event = {
            "type": "response.failed",
            "response": {
                "error": {"code": provider_code, "message": "provider-secret-message"},
            },
        }
    elif shape == "top-code":
        event = {"type": "error", "code": provider_code, "message": "provider-secret-message"}
    else:
        event = {"type": "error", "error": {"code": provider_code}}
    calls: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(
            200,
            content=(
                'data: {"type":"response.output_text.delta","delta":"partial-secret"}\n\n'
                + "data: "
                + json.dumps(event)
                + "\n\n"
            ).encode(),
            headers={"content-type": "text/event-stream"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input=[],
            )
    assert error.value.code.value == expected
    assert str(error.value) == expected
    assert len(calls) == 1


@pytest.mark.parametrize(
    "body",
    [b"not-json-secret", b'{"detail":"secret"}', b"x" * 70000],
    ids=["invalid-json", "admission-detail", "oversize"],
)
async def test_unstructured_or_oversize_http429_still_maps_to_rate_limit(body: bytes) -> None:
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(429, content=body),
        )
    ) as client:
        with pytest.raises(PersonalAuthError) as error:
            await PersonalTransport(http=client).respond(
                bearer=SecretStr("secret"),
                model="chosen",
                input=[],
            )
    assert error.value.code.value == "rate_limited"


async def test_reasoning_summary_and_opaque_content_survive_memory_only_passback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    output: list[JsonValue] = [
        {
            "type": "reasoning",
            "id": "rs_1",
            "summary": [{"type": "summary_text", "text": "summary-secret"}],
            "encrypted_content": "opaque-secret",
        }
    ]
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                "data: "
                + json.dumps(
                    {
                        "type": "response.completed",
                        "response": {
                            "id": "resp_1",
                            "status": "completed",
                            "output": output,
                        },
                    }
                )
                + "\n\n"
            ).encode(),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        transport = PersonalTransport(http=client)
        first = await transport.respond(bearer=SecretStr("secret"), model="chosen", input=[])
        replay = TypeAdapter(list[JsonValue]).validate_python(
            [item.model_dump(mode="json", exclude_unset=True) for item in first.output]
        )
        await transport.respond(bearer=SecretStr("secret"), model="chosen", input=replay)
    second = TypeAdapter(dict[str, JsonValue]).validate_json(requests[1].content)
    assert second["input"] == output
    assert second["store"] is False
    assert "previous_response_id" not in second
    assert first.usage is None
    assert "summary-secret" not in repr(first)
    assert "opaque-secret" not in repr(first)
    assert "summary-secret" not in caplog.text and "opaque-secret" not in caplog.text
