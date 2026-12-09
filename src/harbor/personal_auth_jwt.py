import secrets

import jwt
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from harbor.personal_auth_http import PersonalHTTP
from harbor.personal_auth_types import ISSUER, JWKS_URL, ErrorCode, Identity, PersonalAuthError


class JWTHeader(BaseModel):
    model_config = ConfigDict(strict=True)
    alg: str
    kid: str = Field(min_length=1)


class PublicKey(BaseModel):
    model_config = ConfigDict(strict=True)
    kty: str
    kid: str
    alg: str | None = None
    use: str | None = None
    n: str | None = None
    e: str | None = None


class KeySet(BaseModel):
    keys: list[PublicKey]


async def validate_identity(
    token: str,
    client_id: str,
    http: PersonalHTTP,
    *,
    nonce: str | None,
) -> Identity:
    try:
        header = JWTHeader.model_validate(jwt.get_unverified_header(token))
        if header.alg != "RS256":
            raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
        keys = await http.parse(KeySet, "GET", JWKS_URL)
        matches = [key for key in keys.keys if key.kid == header.kid]
        if len(matches) != 1:
            raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
        key = matches[0]
        if (
            key.kty != "RSA"
            or key.alg not in {None, "RS256"}
            or key.use not in {None, "sig"}
            or key.n is None
            or key.e is None
        ):
            raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
        signing_key = jwt.PyJWK.from_json(key.model_dump_json(exclude_none=True))
        identity = Identity.model_validate(
            jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256"],
                issuer=ISSUER,
                audience=client_id,
                leeway=5,
                options={"require": ["iss", "aud", "sub", "exp", "iat"]},
            )
        )
        if nonce is not None and (
            identity.nonce is None or not secrets.compare_digest(identity.nonce, nonce)
        ):
            raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
        if identity.azp is not None and identity.azp != client_id:
            raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
        if isinstance(identity.aud, list) and len(identity.aud) > 1 and identity.azp != client_id:
            raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
        return identity
    except (jwt.PyJWTError, ValidationError, ValueError, TypeError):
        raise PersonalAuthError(ErrorCode.INVALID_IDENTITY) from None
