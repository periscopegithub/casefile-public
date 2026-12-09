import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from uuid import uuid4

import anyio
import httpx
from pydantic import BaseModel, SecretStr

from harbor.personal_auth_http import PersonalHTTP
from harbor.personal_auth_session import OAuthSession
from harbor.personal_auth_storage import PersonalRepository
from harbor.personal_auth_types import (
    RESOURCE,
    ErrorCode,
    PersonalAuthError,
    PersonalModel,
    PersonalStatus,
    SavedState,
)
from harbor.personal_effort import save_effort, selected_effort
from harbor.personal_keychain import CredentialStore, KeychainStore
from harbor.personal_reasoning import Effort, ReasoningConfiguration, supported_efforts, time_budget
from harbor.personal_transport import PersonalTransport


class ModelCatalog(BaseModel):
    models: list[PersonalModel]


class PersonalConnection:
    provider_label = "ChatGPT (Sign in with ChatGPT)"

    def __init__(
        self,
        data_dir: Path,
        owner_id: str,
        *,
        store: CredentialStore | None = None,
        http: httpx.AsyncClient | None = None,
        clock: Callable[[], float] = time.time,
    ):
        if not owner_id.strip():
            raise PersonalAuthError(ErrorCode.NOT_CONNECTED)
        self.repository = PersonalRepository(data_dir, owner_id, store or KeychainStore())
        self.marker = data_dir.resolve() / "personal-reconnect-required"
        self.http = PersonalHTTP(http)
        self.oauth = OAuthSession(self.repository, self.http, clock)
        self.transport = PersonalTransport(http=http)
        self.clock = clock

    def _status(self, state: SavedState) -> PersonalStatus:
        connected = state.credentials is not None and not self.marker.exists()
        registration = state.registration
        effort = selected_effort(state)
        reasoning = ReasoningConfiguration.for_effort(effort)
        supported = supported_efforts(state.selected_model)
        return PersonalStatus(
            connected=connected,
            ready=bool(
                connected
                and state.readiness_operation is None
                and state.selected_model
                and state.tested_model == state.selected_model
                and state.tested_reasoning == reasoning
                and effort in supported
                and registration
                and state.tested_subject == registration.subject
            ),
            model=state.selected_model,
            tested_model=state.tested_model if connected else None,
            effort=effort,
            supported_efforts=supported,
            tested_effort=state.tested_reasoning.effort
            if connected and state.tested_model and state.tested_reasoning
            else None,
            time_budget_seconds=time_budget(effort),
            generation=state.generation,
            host_id=self.repository.host_id(),
            subject=registration.subject if registration else None,
            email=registration.email if registration else None,
            client_id=registration.client_id if registration else None,
            expires_at=state.credentials.expires_at if connected and state.credentials else None,
            remote_revoked=state.remote_revoked,
            last_test_usage=state.last_test_usage,
            paused_reason=state.paused_reason,
            paused_at=state.paused_at,
        )

    async def _load(self) -> SavedState:
        return await self.repository.load()

    def _guard(self, state: SavedState, expected_generation: str | None = None) -> None:
        if self.marker.exists():
            raise PersonalAuthError(ErrorCode.RECONNECT_REQUIRED)
        if expected_generation is not None and state.generation != expected_generation:
            raise PersonalAuthError(ErrorCode.SESSION_CHANGED)
        if state.credentials is None:
            raise PersonalAuthError(ErrorCode.NOT_CONNECTED)

    async def status(self) -> PersonalStatus:
        async with self.repository.locked():
            return self._status(await self._load())

    async def invalidate(self, expected_generation: str, reason: ErrorCode) -> PersonalStatus:
        async with self.repository.locked():
            current = await self._load()
            if current.generation != expected_generation:
                return self._status(current)
            updated = current.model_copy(
                update={
                    "tested_model": None,
                    "last_test_usage": None,
                    "generation": str(uuid4()),
                    "credentials": None
                    if reason == ErrorCode.REAUTH_REQUIRED
                    else current.credentials,
                    "paused_reason": reason.value,
                    "paused_at": self.clock(),
                }
            )
            await self.repository.save(updated)
            return self._status(updated)

    async def begin(self, redirect_uri: str) -> str:
        async with self.repository.locked():
            return await self.oauth.begin(await self._load(), redirect_uri)

    async def complete(
        self,
        code: str,
        state: str,
        client_id: str | None = None,
    ) -> PersonalStatus:
        async with self.repository.locked():
            updated = await self.oauth.complete(await self._load(), code, state, client_id)
            if updated.paused_reason is not None:
                updated = updated.model_copy(update={"paused_reason": None, "paused_at": None})
                await self.repository.save(updated)
            self.marker.unlink(missing_ok=True)
            return self._status(updated)

    async def access_token(self, expected_generation: str | None = None) -> SecretStr:
        async with self.repository.locked():
            state = await self._load()
            self._guard(state, expected_generation)
            updated: SavedState | None = None
            with anyio.CancelScope(shield=True):
                updated = await self.oauth.refresh(state)
            if updated is None:
                raise PersonalAuthError(ErrorCode.REAUTH_REQUIRED)
            self._guard(updated, expected_generation)
            if updated.credentials is None:
                raise PersonalAuthError(ErrorCode.NOT_CONNECTED)
            return updated.credentials.access_token

    async def models(self) -> list[PersonalModel]:
        before = await self.status()
        token = await self.access_token(before.generation)
        catalog = await self.http.parse(
            ModelCatalog,
            "GET",
            RESOURCE + "/models",
            bearer=token.get_secret_value(),
        )
        visible = [model for model in catalog.models if model.visibility == "list"]
        async with self.repository.locked():
            state = await self._load()
            self._guard(state, before.generation)
            if state.selected_model and state.selected_model not in {
                model.slug for model in visible
            }:
                await self.repository.save(
                    state.model_copy(
                        update={
                            "tested_model": None,
                            "last_test_usage": None,
                        }
                    )
                )
        return visible

    async def select_model(self, slug: str) -> PersonalStatus:
        before = await self.status()
        catalog = await self.models()
        if slug not in {model.slug for model in catalog}:
            raise PersonalAuthError(ErrorCode.MODEL_UNAVAILABLE)
        async with self.repository.locked():
            state = await self._load()
            self._guard(state, before.generation)
            if state.selected_model != slug:
                state = state.model_copy(
                    update={
                        "selected_model": slug,
                        "tested_model": None,
                        "generation": str(uuid4()),
                        "last_test_usage": None,
                    }
                )
                await self.repository.save(state)
            return self._status(state)

    async def select_effort(
        self, model: str, effort: Effort, expected_generation: str
    ) -> PersonalStatus:
        catalog = await self.models()
        if model not in {item.slug for item in catalog}:
            raise PersonalAuthError(ErrorCode.MODEL_UNAVAILABLE)
        async with self.repository.locked():
            state = await self._load()
            self._guard(state, expected_generation)
            updated = save_effort(state, model, effort)
            if updated is not state:
                await self.repository.save(updated)
            return self._status(updated)

    async def test(self, *, guard: Callable[[], Awaitable[None]] | None = None) -> PersonalStatus:
        before = await self.status()
        with anyio.fail_after(before.time_budget_seconds):
            return await self._test(before.generation, guard)

    async def _test(
        self, generation: str, guard: Callable[[], Awaitable[None]] | None = None
    ) -> PersonalStatus:
        async with self.repository.locked():
            state = await self._load()
            self._guard(state, generation)
            if state.selected_model is None:
                raise PersonalAuthError(ErrorCode.MODEL_UNAVAILABLE)
            await self.repository.save(
                state.model_copy(
                    update={
                        "tested_model": None,
                        "last_test_usage": None,
                    }
                )
            )
        catalog = await self.models()
        if state.selected_model not in {model.slug for model in catalog}:
            raise PersonalAuthError(ErrorCode.MODEL_UNAVAILABLE)
        reasoning = ReasoningConfiguration.for_effort(selected_effort(state))
        if reasoning.effort not in supported_efforts(state.selected_model):
            raise PersonalAuthError(ErrorCode.INVALID_INPUT)
        token = await self.access_token(state.generation)
        if guard is not None:
            await guard()
        response = await self.transport.respond(
            bearer=token,
            model=state.selected_model,
            input=[{"role": "user", "content": "Reply with OK."}],
            reasoning=reasoning,
        )
        async with self.repository.locked():
            current = await self._load()
            self._guard(current, state.generation)
            if guard is not None:
                await guard()
            updated = current.model_copy(
                update={
                    "tested_model": state.selected_model,
                    "tested_reasoning": reasoning,
                    "tested_subject": state.registration.subject if state.registration else None,
                    "last_test_usage": response.usage,
                    "paused_reason": None,
                    "paused_at": None,
                }
            )
            await self.repository.save(updated)
            try:
                if guard is not None:
                    await guard()
            except PersonalAuthError:
                await self.repository.save(
                    current.model_copy(update={"tested_model": None, "last_test_usage": None})
                )
                raise
            return self._status(updated)

    async def disconnect(self) -> PersonalStatus:
        async with self.repository.locked():
            state = await self._load()
            updated = state.model_copy(
                update={
                    "credentials": None,
                    "pending": None,
                    "tested_model": None,
                    "generation": str(uuid4()),
                    "remote_revoked": None,
                    "last_test_usage": None,
                }
            )
            await self.repository.save(updated)
        with anyio.CancelScope(shield=True):
            revoked = await self.oauth.revoke(state)
            async with self.repository.locked():
                current = await self._load()
                if current.generation == updated.generation:
                    current = current.model_copy(update={"remote_revoked": revoked})
                    await self.repository.save(current)
                return self._status(current)
        return await self.status()
