from collections.abc import Awaitable, Callable, Sequence
from typing import Protocol

from pydantic import JsonValue, SecretStr

from harbor.personal_auth_response import PersonalResponse, PersonalTool
from harbor.personal_auth_types import ErrorCode, PersonalModel, PersonalStatus
from harbor.personal_reasoning import Effort, ReasoningConfiguration


class ModelTransport(Protocol):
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
    ) -> PersonalResponse: ...


class ModelConnection(Protocol):
    @property
    def provider_label(self) -> str: ...

    @property
    def transport(self) -> ModelTransport: ...

    async def status(self) -> PersonalStatus: ...

    async def access_token(self, expected_generation: str | None = None) -> SecretStr: ...

    async def invalidate(self, expected_generation: str, reason: ErrorCode) -> PersonalStatus: ...

    async def begin(self, redirect_uri: str) -> str: ...

    async def complete(
        self, code: str, state: str, client_id: str | None = None
    ) -> PersonalStatus: ...

    async def models(self) -> list[PersonalModel]: ...

    async def select_model(self, slug: str) -> PersonalStatus: ...

    async def select_effort(
        self, model: str, effort: Effort, expected_generation: str
    ) -> PersonalStatus: ...

    async def test(
        self, *, guard: Callable[[], Awaitable[None]] | None = None
    ) -> PersonalStatus: ...

    async def disconnect(self) -> PersonalStatus: ...
