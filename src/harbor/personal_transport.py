import re
from collections.abc import AsyncIterator, Sequence
from typing import Final, assert_never

import anyio
import httpx
from pydantic import JsonValue, SecretStr, ValidationError

from harbor.personal_auth_failures import reject_response, stream_failure
from harbor.personal_auth_http import PersonalHTTP
from harbor.personal_auth_response import (
    CompletedOutputItem,
    PersonalResponse,
    PersonalTool,
    ResponseOutput,
    StreamEvent,
)
from harbor.personal_auth_types import RESOURCE, ErrorCode, PersonalAuthError
from harbor.personal_reasoning import ReasoningConfiguration, supported_efforts

RESPONSES_URL: Final = RESOURCE + "/responses"


async def events(response: httpx.Response, max_bytes: int) -> AsyncIterator[tuple[str, str]]:
    buffer = bytearray()
    count = 0
    event_name = ""
    data: list[str] = []
    skip_lf = False
    first_line = True
    async for chunk in response.aiter_bytes():
        count += len(chunk)
        if count > max_bytes:
            raise PersonalAuthError(ErrorCode.RESPONSE_TOO_LARGE)
        buffer.extend(chunk)
        while buffer:
            if skip_lf:
                skip_lf = False
                if buffer[0] == 10:
                    del buffer[0]
            delimiter = re.search(rb"[\r\n]", buffer)
            if delimiter is None:
                break
            position = delimiter.start()
            raw = buffer[:position]
            skip_lf = buffer[position] == 13
            del buffer[: position + 1]
            line = raw.decode("utf-8")
            if first_line:
                line = line.removeprefix("\ufeff")
                first_line = False
            if not line:
                if data:
                    yield event_name, "\n".join(data)
                data = []
                event_name = ""
            elif line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
            elif line.startswith("event:"):
                event_name = line[6:].removeprefix(" ")


class PersonalTransport:
    def __init__(
        self,
        *,
        http: httpx.AsyncClient | None = None,
        max_response_bytes: int = 2 * 1024 * 1024,
        timeout: float = 90,
    ):
        self.http = PersonalHTTP(http)
        self.max_response_bytes = max_response_bytes
        self.timeout = timeout

    async def respond(
        self,
        *,
        bearer: SecretStr,
        model: str,
        input: JsonValue,
        tools: Sequence[PersonalTool] = (),
        allowed_tools: frozenset[str] = frozenset(),
        require_tool: bool = False,
        forbid_tools: bool = False,
        json_output: bool = False,
        reasoning: ReasoningConfiguration | None = None,
    ) -> PersonalResponse:
        if any(tool.name not in allowed_tools for tool in tools):
            raise PersonalAuthError(ErrorCode.TOOL_NOT_ALLOWED)
        if require_tool and (forbid_tools or not tools):
            raise PersonalAuthError(ErrorCode.INVALID_INPUT)
        if not model.strip() or not bearer.get_secret_value():
            raise PersonalAuthError(ErrorCode.MODEL_UNAVAILABLE)
        normalized_input: list[JsonValue]
        match input:
            case str():
                normalized_input = [{"role": "user", "content": input}]
            case list():
                normalized_input = input
            case bool() | int() | float() | dict() | None:
                raise PersonalAuthError(ErrorCode.INVALID_INPUT)
            case unreachable:
                assert_never(unreachable)
        if any(
            not isinstance(item, dict) or item.get("role") == "system" for item in normalized_input
        ):
            raise PersonalAuthError(ErrorCode.INVALID_INPUT)
        payload = {
            "model": model,
            "input": normalized_input,
            "store": False,
            "stream": True,
            "tools": [
                {
                    "type": "namespace",
                    "name": "harbor",
                    "description": "Harbor Ledger tools.",
                    "tools": [tool.model_dump(mode="json") for tool in tools],
                }
            ]
            if tools
            else [],
        }
        if tools:
            payload["tool_choice"] = (
                "required" if require_tool else "none" if forbid_tools else "auto"
            )
        if json_output:
            payload["text"] = {"format": {"type": "json_object"}}
        if reasoning is not None:
            if reasoning.effort not in supported_efforts(model):
                raise PersonalAuthError(ErrorCode.INVALID_INPUT)
            if reasoning.effort != "model_default":
                payload["reasoning"] = {"effort": reasoning.effort}
        limit = reasoning.time_budget_seconds if reasoning is not None else self.timeout
        remaining = min(limit, anyio.current_effective_deadline() - anyio.current_time())
        if remaining <= 0:
            raise PersonalAuthError(ErrorCode.STREAM_INTERRUPTED)
        completed_items: dict[int, ResponseOutput] = {}
        try:
            with anyio.fail_after(remaining):
                async with (
                    self.http.client() as client,
                    client.stream(
                        "POST",
                        RESPONSES_URL,
                        json=payload,
                        follow_redirects=False,
                        timeout=httpx.Timeout(
                            remaining,
                            connect=min(10, remaining),
                            write=min(30, remaining),
                            pool=min(10, remaining),
                        ),
                        headers={
                            "Authorization": "Bearer " + bearer.get_secret_value(),
                            "Accept": "text/event-stream",
                            "Content-Type": "application/json",
                        },
                    ) as response,
                ):
                    if response.status_code != 200:
                        await reject_response(response, self.max_response_bytes)
                    content_type = response.headers.get("content-type", "")
                    if content_type and content_type.split(";", 1)[0] != "text/event-stream":
                        raise PersonalAuthError(ErrorCode.INVALID_RESPONSE)
                    async for name, data in events(response, self.max_response_bytes):
                        if data == "[DONE]":
                            break
                        event = StreamEvent.model_validate_json(data)
                        if event.type == "response.output_item.done":
                            done = CompletedOutputItem.model_validate_json(data)
                            if done.output_index in completed_items:
                                raise PersonalAuthError(ErrorCode.INVALID_RESPONSE)
                            completed_items[done.output_index] = done.item
                        if name and name != event.type:
                            raise PersonalAuthError(ErrorCode.INVALID_RESPONSE)
                        if event.type in {"response.failed", "error"}:
                            raise PersonalAuthError(stream_failure(event))
                        if event.type == "response.incomplete":
                            raise PersonalAuthError(ErrorCode.RESPONSE_INCOMPLETE)
                        if event.type == "response.completed":
                            result = PersonalResponse.model_validate(event.response)
                            if completed_items:
                                if sorted(completed_items) != list(range(len(completed_items))):
                                    raise PersonalAuthError(ErrorCode.INVALID_RESPONSE)
                                output = [
                                    completed_items[index] for index in sorted(completed_items)
                                ]
                                if result.output and result.output != output:
                                    raise PersonalAuthError(ErrorCode.INVALID_RESPONSE)
                                result = result.model_copy(update={"output": output})
                            for item in result.output:
                                if item.type == "function_call" and (
                                    item.name not in allowed_tools
                                    or item.name not in {tool.name for tool in tools}
                                    or not item.call_id
                                    or item.arguments is None
                                    or item.namespace not in {None, "harbor"}
                                ):
                                    raise PersonalAuthError(ErrorCode.TOOL_NOT_ALLOWED)
                            return result
        except (httpx.HTTPError, TimeoutError):
            raise PersonalAuthError(ErrorCode.STREAM_INTERRUPTED) from None
        except (ValidationError, UnicodeError, ValueError):
            raise PersonalAuthError(ErrorCode.INVALID_RESPONSE) from None
        raise PersonalAuthError(ErrorCode.STREAM_INTERRUPTED)
