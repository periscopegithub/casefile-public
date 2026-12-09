import logging
from typing import NoReturn

import httpx
from pydantic import ValidationError

from harbor.personal_auth_response import ProviderFailure, StreamEvent
from harbor.personal_auth_types import ErrorCode, PersonalAuthError


def provider_code(failure: ProviderFailure, fallback: ErrorCode) -> ErrorCode:
    code = failure.error.code if failure.error is not None else failure.code
    if code == "subscription_sharing_usage_limit_exceeded":
        return ErrorCode.USAGE_LIMIT_EXCEEDED
    if code == "subscription_sharing_usage_unavailable":
        return ErrorCode.USAGE_UNAVAILABLE
    return fallback


def stream_failure(event: StreamEvent) -> ErrorCode:
    failure: ProviderFailure = event
    if event.type == "response.failed":
        try:
            failure = ProviderFailure.model_validate(event.response)
        except ValidationError:
            return ErrorCode.RESPONSE_FAILED
    return provider_code(failure, ErrorCode.RESPONSE_FAILED)


async def reject_response(response: httpx.Response, max_bytes: int) -> NoReturn:
    if response.status_code == 401:
        raise PersonalAuthError(ErrorCode.REAUTH_REQUIRED)
    fallback = ErrorCode.RATE_LIMITED if response.status_code == 429 else ErrorCode.REQUEST_FAILED
    payload = bytearray()
    failure = ProviderFailure()
    async for chunk in response.aiter_bytes():
        if len(payload) + len(chunk) > min(max_bytes, 65536):
            break
        payload.extend(chunk)
    else:
        try:
            failure = ProviderFailure.model_validate_json(payload)
        except ValidationError:
            pass
    error = failure.error
    # The provider's message can echo the request, so only its status and error fields are logged,
    # each cut to 100 characters and quoted, so a line break in one cannot start a new log line.
    logging.getLogger("harbor.personal").warning(
        "personal_provider.refused status=%s type=%r code=%r param=%r",
        response.status_code,
        clipped(error.type if error else None),
        clipped(error.code if error else failure.code),
        clipped(error.param if error else None),
    )
    raise PersonalAuthError(provider_code(failure, fallback))


def clipped(value: object) -> str | None:
    if value is None:
        return None
    return (value if isinstance(value, str) else repr(value))[:100]
