import json
import time
from collections.abc import AsyncIterator
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from pydantic import JsonValue, TypeAdapter

from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import (
    CALLBACK_PATH,
    DISCOVERY_URL,
    ISSUER,
    JWKS_URL,
    RESOURCE,
    SCOPES,
    TOKEN_URL,
)


class MemoryStore:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}
        self.writes = 0

    def load(self, account: str) -> str | None:
        return self.values.get(account)

    def save(self, account: str, value: str) -> None:
        self.values[account] = value
        self.writes += 1

    def delete(self, account: str) -> None:
        self.values.pop(account, None)


def completed_stream(output: list[JsonValue] | None = None) -> bytes:
    return (
        "event: response.completed\ndata: "
        + json.dumps(
            {
                "type": "response.completed",
                "response": {
                    "id": "resp_test",
                    "status": "completed",
                    "output": output
                    if output is not None
                    else [
                        {
                            "id": "msg_test",
                            "type": "message",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "OK"}],
                        }
                    ],
                    "usage": {"input_tokens": 4, "output_tokens": 1, "total_tokens": 5},
                },
            }
        )
        + "\n\n"
    ).encode()


class Environment:
    def __init__(self, path: Path):
        self.path = path
        self.store = MemoryStore()
        self.now = time.time()
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.requests: list[httpx.Request] = []
        self.nonce = ""
        self.claim_overrides: dict[str, JsonValue] = {}
        self.scope = SCOPES
        self.refreshes = 0
        self.token_status = 200
        self.stream = completed_stream()
        self.revocation_status = 200
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
        self.manager = PersonalConnection(
            path, "owner", store=self.store, http=self.http, clock=lambda: self.now
        )

    def token_response(self, refresh: bool) -> httpx.Response:
        if self.token_status != 200:
            return httpx.Response(
                self.token_status,
                json={
                    "error": "invalid_grant",
                    "error_description": "secret-provider-text",
                },
            )
        claims: dict[str, JsonValue] = {
            "iss": ISSUER,
            "aud": "oaiapp_test",
            "sub": "subject-test",
            "exp": int(time.time()) + 3600,
            "iat": int(time.time()),
            "nonce": self.nonce,
            "email": "owner@example.test",
        }
        claims.update(self.claim_overrides)
        identity = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "test-key"})
        if refresh:
            self.refreshes += 1
        return httpx.Response(
            200,
            json={
                "access_token": f"access-secret-{self.refreshes}",
                "refresh_token": f"refresh-secret-{self.refreshes}",
                "id_token": identity,
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": self.scope,
            },
        )

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url == TOKEN_URL:
            params = parse_qs(request.content.decode())
            return self.token_response(params["grant_type"] == ["refresh_token"])
        if url == JWKS_URL:
            public = TypeAdapter(dict[str, JsonValue]).validate_json(
                RSAAlgorithm.to_jwk(self.key.public_key())
            )
            public["kid"] = "test-key"
            return httpx.Response(200, json={"keys": [public]})
        if url == RESOURCE + "/models":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"slug": "model-b", "display_name": "Model B", "visibility": "list"},
                        {"slug": "hidden", "display_name": "Hidden", "visibility": "hidden"},
                        {"slug": "model-a", "display_name": "Model A", "visibility": "list"},
                    ]
                },
            )
        if url == RESOURCE + "/responses":
            return httpx.Response(
                200, content=self.stream, headers={"content-type": "text/event-stream"}
            )
        if url == DISCOVERY_URL:
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "revocation_endpoint": ISSUER + "/oauth/revoke",
                },
            )
        if url == ISSUER + "/oauth/revoke":
            return httpx.Response(self.revocation_status)
        raise AssertionError(f"Unexpected endpoint: {url}")

    async def begin(self) -> dict[str, list[str]]:
        url = await self.manager.begin("http://127.0.0.1:8123" + CALLBACK_PATH)
        params = parse_qs(urlsplit(url).query)
        self.nonce = params["nonce"][0]
        return params

    async def connect(self) -> None:
        params = await self.begin()
        await self.manager.complete("code-secret", params["state"][0], "oaiapp_test")


@pytest.fixture
async def env(tmp_path: Path) -> AsyncIterator[Environment]:
    value = Environment(tmp_path)
    async with value.http:
        yield value


def test_memory_store_isolates_accounts_and_deletes_one() -> None:
    store = MemoryStore()
    store.save("a", "first")
    store.save("b", "second")
    store.delete("a")
    assert store.load("a") is None
    assert store.load("b") == "second"
