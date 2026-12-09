from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import TypeVar
from urllib.parse import urlsplit

import anyio
import httpx
from pydantic import BaseModel, ValidationError

from harbor.personal_auth_types import ErrorCode, PersonalAuthError

Boundary = TypeVar("Boundary", bound=BaseModel)


class OAuthFailure(BaseModel):
    error: str = ""


class Discovery(BaseModel):
    issuer: str
    revocation_endpoint: str


class PersonalHTTP:
    def __init__(self, http: httpx.AsyncClient | None = None):
        self.http = http

    @asynccontextmanager
    async def client(self) -> AsyncIterator[httpx.AsyncClient]:
        if self.http is not None:
            yield self.http
            return
        async with httpx.AsyncClient(
            http2=True,
            timeout=httpx.Timeout(30, connect=10),
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_connections=5, max_keepalive_connections=2),
        ) as client:
            yield client

    async def request(
        self,
        method: str,
        url: str,
        *,
        data: Mapping[str, str] | None = None,
        bearer: str | None = None,
    ) -> bytes:
        headers = {"Accept": "application/json"}
        if bearer is not None:
            headers["Authorization"] = "Bearer " + bearer
        try:
            with anyio.fail_after(40):
                async with (
                    self.client() as client,
                    client.stream(
                        method,
                        url,
                        data=data,
                        headers=headers,
                        follow_redirects=False,
                    ) as response,
                ):
                    payload = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(payload) + len(chunk) > 1024 * 1024:
                            raise PersonalAuthError(ErrorCode.RESPONSE_TOO_LARGE)
                        payload.extend(chunk)
                    if response.status_code != 200:
                        self.reject(response.status_code, bytes(payload))
                    return bytes(payload)
        except (httpx.HTTPError, TimeoutError, ValueError):
            raise PersonalAuthError(ErrorCode.REQUEST_FAILED) from None

    @staticmethod
    def reject(status: int, payload: bytes) -> None:
        if status == 401:
            raise PersonalAuthError(ErrorCode.REAUTH_REQUIRED)
        try:
            failure = OAuthFailure.model_validate_json(payload)
        except ValidationError:
            raise PersonalAuthError(ErrorCode.REQUEST_FAILED) from None
        if failure.error in {"invalid_grant", "invalid_token", "invalid_client"}:
            raise PersonalAuthError(ErrorCode.REAUTH_REQUIRED)
        raise PersonalAuthError(ErrorCode.REQUEST_FAILED)

    async def parse(
        self,
        model: type[Boundary],
        method: str,
        url: str,
        *,
        data: Mapping[str, str] | None = None,
        bearer: str | None = None,
    ) -> Boundary:
        raw = await self.request(method, url, data=data, bearer=bearer)
        try:
            return model.model_validate_json(raw)
        except ValidationError:
            raise PersonalAuthError(ErrorCode.INVALID_RESPONSE) from None


def trusted_auth_url(url: str) -> bool:
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.netloc == "auth.openai.com"
        and not parsed.fragment
        and not parsed.query
    )
