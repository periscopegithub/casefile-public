import time

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import JsonValue
from test_personal_auth_support import Environment
from test_personal_auth_support import env as env

from harbor.personal_auth_jwt import validate_identity
from harbor.personal_auth_types import ISSUER, ErrorCode, PersonalAuthError

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("claim", "value"),
    [
        ("iss", "https://attacker.test"),
        ("aud", "other-client"),
        ("exp", 1),
        ("nonce", "wrong"),
        ("sub", ""),
        ("iat", 9999999999),
        ("azp", "other-client"),
        ("aud", ["oaiapp_test", "other-client"]),
    ],
)
async def test_untrusted_identity_never_connects(
    env: Environment,
    claim: str,
    value: JsonValue,
) -> None:
    env.claim_overrides[claim] = value
    with pytest.raises(PersonalAuthError) as error:
        await env.connect()
    assert error.value.code == ErrorCode.INVALID_IDENTITY
    assert not (await env.manager.status()).connected


@pytest.mark.parametrize("algorithm", ["RS256", "HS256", "none"])
async def test_invalid_signature_and_algorithm_are_rejected(
    env: Environment, algorithm: str
) -> None:
    claims = {
        "iss": ISSUER,
        "aud": "oaiapp_test",
        "sub": "user",
        "nonce": "n",
        "iat": int(time.time()),
        "exp": int(time.time()) + 3600,
    }
    if algorithm == "RS256":
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        token = jwt.encode(claims, other, algorithm=algorithm, headers={"kid": "test-key"})
    else:
        token = jwt.encode(
            claims,
            "x" * 32 if algorithm == "HS256" else "",
            algorithm=algorithm,
            headers={"kid": "test-key"},
        )
    with pytest.raises(PersonalAuthError) as error:
        await validate_identity(token, "oaiapp_test", env.manager.http, nonce="n")
    assert error.value.code == ErrorCode.INVALID_IDENTITY


async def test_failed_reauthorization_preserves_active_identity(env: Environment) -> None:
    await env.connect()
    before = await env.manager.status()
    env.claim_overrides["sub"] = "different-subject"
    with pytest.raises(PersonalAuthError):
        await env.connect()
    after = await env.manager.status()
    assert after.connected and after.subject == before.subject
    assert after.generation == before.generation


async def test_provider_failure_is_sanitized_and_not_retried(env: Environment) -> None:
    env.token_status = 400
    with pytest.raises(PersonalAuthError) as error:
        await env.connect()
    assert error.value.code == ErrorCode.REAUTH_REQUIRED
    assert "secret" not in str(error.value)
    assert error.value.__suppress_context__ is False
    assert len(env.requests) == 1


async def test_http_exception_does_not_expose_credentials(env: Environment) -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("access-secret in upstream error", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail)) as client:
        env.manager.http.http = client
        with pytest.raises(PersonalAuthError) as error:
            await env.connect()
    assert str(error.value) == ErrorCode.REQUEST_FAILED
    assert error.value.__suppress_context__
