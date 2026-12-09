import base64
import hashlib
import re
import secrets
from collections.abc import Callable
from urllib.parse import urlencode, urlsplit
from uuid import uuid4

from pydantic import SecretStr

from harbor.personal_auth_http import Discovery, PersonalHTTP, trusted_auth_url
from harbor.personal_auth_jwt import validate_identity
from harbor.personal_auth_storage import PersonalRepository
from harbor.personal_auth_types import (
    AUTHORIZE_URL,
    CALLBACK_PATH,
    DISCOVERY_URL,
    ISSUER,
    REQUIRED_SCOPES,
    RESOURCE,
    SCOPES,
    TOKEN_URL,
    Credentials,
    ErrorCode,
    Pending,
    PersonalAuthError,
    Registration,
    SavedState,
    Tokens,
)


class OAuthSession:
    def __init__(
        self, repository: PersonalRepository, http: PersonalHTTP, clock: Callable[[], float]
    ):
        self.repository = repository
        self.http = http
        self.clock = clock

    async def begin(self, saved: SavedState, redirect_uri: str) -> str:
        try:
            uri = urlsplit(redirect_uri)
            valid = (
                uri.scheme == "http"
                and uri.hostname == "127.0.0.1"
                and uri.port is not None
                and uri.port > 0
                and uri.netloc == f"127.0.0.1:{uri.port}"
                and uri.path == CALLBACK_PATH
                and not uri.query
                and not uri.fragment
            )
        except ValueError:
            valid = False
        if not valid:
            raise PersonalAuthError(ErrorCode.INVALID_CALLBACK)
        pending = Pending(
            state=SecretStr(secrets.token_urlsafe(32)),
            nonce=SecretStr(secrets.token_urlsafe(32)),
            verifier=SecretStr(secrets.token_urlsafe(64)),
            redirect_uri=redirect_uri,
            client_id=saved.registration.client_id
            if saved.registration
            else "dynamic_agent_client",
            expires_at=self.clock() + 600,
        )
        challenge = (
            base64.urlsafe_b64encode(
                hashlib.sha256(pending.verifier.get_secret_value().encode()).digest()
            )
            .decode()
            .rstrip("=")
        )
        params = {
            "client_id": pending.client_id,
            "ext_agent_host_id": self.repository.host_id(),
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": SCOPES,
            "resource": RESOURCE,
            "state": pending.state.get_secret_value(),
            "nonce": pending.nonce.get_secret_value(),
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        }
        if saved.registration is None:
            params["agent_name_hint"] = "Harbor Ledger"
        await self.repository.save(saved.model_copy(update={"pending": pending}))
        return AUTHORIZE_URL + "?" + urlencode(params)

    async def complete(
        self,
        saved: SavedState,
        code: str,
        state: str,
        client_id: str | None,
        *,
        before_save: Callable[[], None] | None = None,
    ) -> SavedState:
        pending = saved.pending
        await self.repository.save(saved.model_copy(update={"pending": None}))
        if (
            pending is None
            or pending.expires_at <= self.clock()
            or not secrets.compare_digest(pending.state.get_secret_value().encode(), state.encode())
            or not code
            or len(code) > 8192
        ):
            raise PersonalAuthError(ErrorCode.INVALID_CALLBACK)
        issued = client_id or pending.client_id
        if (
            issued == "dynamic_agent_client"
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", issued)
            or (pending.client_id != "dynamic_agent_client" and issued != pending.client_id)
        ):
            raise PersonalAuthError(ErrorCode.INVALID_CALLBACK)
        tokens = await self.http.parse(
            Tokens,
            "POST",
            TOKEN_URL,
            data={
                "grant_type": "authorization_code",
                "client_id": issued,
                "code": code,
                "code_verifier": pending.verifier.get_secret_value(),
                "redirect_uri": pending.redirect_uri,
                "resource": RESOURCE,
            },
        )
        if tokens.id_token is None:
            raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
        identity = await validate_identity(
            tokens.id_token.get_secret_value(),
            issued,
            self.http,
            nonce=pending.nonce.get_secret_value(),
        )
        if saved.registration is not None and identity.sub != saved.registration.subject:
            raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
        credentials = self.credentials(tokens, previous=None)
        updated = saved.model_copy(
            update={
                "registration": Registration(
                    client_id=issued, subject=identity.sub, email=identity.email
                ),
                "credentials": credentials,
                "pending": None,
                "tested_model": None,
                "generation": str(uuid4()),
                "remote_revoked": None,
                "last_test_usage": None,
            }
        )
        if before_save is not None:
            before_save()
        await self.repository.save(updated)
        return updated

    def credentials(self, tokens: Tokens, previous: Credentials | None) -> Credentials:
        scopes = (
            tuple(tokens.scope.split())
            if tokens.scope is not None
            else (previous.scopes if previous is not None else ())
        )
        if not REQUIRED_SCOPES.issubset(scopes):
            raise PersonalAuthError(ErrorCode.MISSING_SCOPE)
        if tokens.token_type.lower() != "bearer":
            raise PersonalAuthError(ErrorCode.INVALID_RESPONSE)
        identity_token = tokens.id_token or (previous.id_token if previous is not None else None)
        if identity_token is None:
            raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
        return Credentials(
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            id_token=identity_token,
            scopes=scopes,
            expires_at=self.clock() + tokens.expires_in,
        )

    async def refresh(self, saved: SavedState) -> SavedState:
        previous = saved.credentials
        registration = saved.registration
        if previous is None or registration is None:
            raise PersonalAuthError(ErrorCode.NOT_CONNECTED)
        if previous.expires_at > self.clock() + 60:
            return saved
        try:
            tokens = await self.http.parse(
                Tokens,
                "POST",
                TOKEN_URL,
                data={
                    "grant_type": "refresh_token",
                    "client_id": registration.client_id,
                    "refresh_token": previous.refresh_token.get_secret_value(),
                    "resource": RESOURCE,
                },
            )
            if tokens.id_token is not None:
                identity = await validate_identity(
                    tokens.id_token.get_secret_value(),
                    registration.client_id,
                    self.http,
                    nonce=None,
                )
                if identity.sub != registration.subject:
                    raise PersonalAuthError(ErrorCode.INVALID_IDENTITY)
            credentials = self.credentials(tokens, previous)
        except PersonalAuthError:
            await self.repository.save(
                saved.model_copy(
                    update={
                        "credentials": None,
                        "tested_model": None,
                        "generation": str(uuid4()),
                    }
                )
            )
            raise
        updated = saved.model_copy(update={"credentials": credentials})
        await self.repository.save(updated)
        return updated

    async def revoke(self, saved: SavedState) -> bool | None:
        if saved.credentials is None or saved.registration is None:
            return None
        try:
            discovery = await self.http.parse(Discovery, "GET", DISCOVERY_URL)
            if discovery.issuer != ISSUER or not trusted_auth_url(discovery.revocation_endpoint):
                return False
            await self.http.request(
                "POST",
                discovery.revocation_endpoint,
                data={
                    "token": saved.credentials.refresh_token.get_secret_value(),
                    "token_type_hint": "refresh_token",
                    "client_id": saved.registration.client_id,
                },
            )
        except PersonalAuthError:
            return False
        return True
