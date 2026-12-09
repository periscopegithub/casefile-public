from collections.abc import Awaitable, Callable

from fastapi import HTTPException

from harbor.admin_test_contracts import AdminTestPayload
from harbor.model_connection import ModelConnection
from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_response import PersonalUsage
from harbor.personal_auth_types import ErrorCode, PersonalAuthError, SavedState
from harbor.personal_effort import selected_effort


def test_connection(connection: ModelConnection) -> PersonalConnection:
    if not isinstance(connection, PersonalConnection):
        raise PersonalAuthError(ErrorCode.INVALID_INPUT)
    return connection


def guard_state(connection: PersonalConnection, state: SavedState, pin: AdminTestPayload) -> None:
    if connection.marker.exists():
        raise PersonalAuthError(ErrorCode.RECONNECT_REQUIRED)
    if state.credentials is None:
        raise PersonalAuthError(ErrorCode.NOT_CONNECTED)
    if (state.generation, state.selected_model, selected_effort(state)) != (
        pin.expected_generation,
        pin.model,
        pin.reasoning.effort,
    ):
        raise PersonalAuthError(ErrorCode.SESSION_CHANGED)


async def clear_readiness(connection: PersonalConnection, pin: AdminTestPayload) -> None:
    async with connection.repository.locked():
        state = await connection.repository.load()
        guard_state(connection, state, pin)
        await connection.repository.save(
            state.model_copy(
                update={
                    "tested_model": None,
                    "last_test_usage": None,
                }
            )
        )


async def dispatch_test(
    connection: PersonalConnection, pin: AdminTestPayload, guard: Callable[[], Awaitable[None]]
) -> PersonalUsage | None:
    catalog = await connection.models()
    if pin.model not in {model.slug for model in catalog}:
        raise PersonalAuthError(ErrorCode.MODEL_UNAVAILABLE)
    token = await connection.access_token(pin.expected_generation)
    await guard()
    response = await connection.transport.respond(
        bearer=token,
        model=pin.model,
        input=[{"role": "user", "content": "Reply with OK."}],
        reasoning=pin.reasoning,
    )
    return response.usage


async def commit_readiness(
    connection: PersonalConnection,
    pin: AdminTestPayload,
    usage: PersonalUsage | None,
    *,
    operation_id: str,
    guard: Callable[[], Awaitable[None]],
) -> None:
    async with connection.repository.locked():
        state = await connection.repository.load()
        guard_state(connection, state, pin)
        await guard()
        state = state.model_copy(update={"readiness_operation": operation_id})
        await connection.repository.save(state)
        await connection.repository.save(
            state.model_copy(
                update={
                    "tested_model": pin.model,
                    "tested_reasoning": pin.reasoning,
                    "tested_subject": state.registration.subject if state.registration else None,
                    "last_test_usage": usage,
                    "paused_reason": None,
                    "paused_at": None,
                }
            )
        )
        try:
            await guard()
        except (HTTPException, PersonalAuthError, TimeoutError):
            await connection.repository.save(
                state.model_copy(
                    update={
                        "tested_model": None,
                        "last_test_usage": None,
                    }
                )
            )
            raise


async def release_readiness(
    connection: PersonalConnection,
    pin: AdminTestPayload,
    operation_id: str,
    *,
    guard: Callable[[], Awaitable[None]],
) -> None:
    async with connection.repository.locked():
        state = await connection.repository.load()
        guard_state(connection, state, pin)
        if state.readiness_operation != operation_id:
            raise PersonalAuthError(ErrorCode.SESSION_CHANGED)
        await guard()
        await connection.repository.save(state.model_copy(update={"readiness_operation": None}))
        try:
            await guard()
        except (HTTPException, PersonalAuthError, TimeoutError):
            await connection.repository.save(state)
            raise
