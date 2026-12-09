import hashlib
import os
import time
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

import anyio
from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from harbor.auth import Identity
from harbor.config import Settings
from harbor.model_connection import ModelConnection
from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import ErrorCode, PersonalAuthError
from harbor.personal_gate import require_ai_admin


class CallbackParameters(BaseModel):
    model_config = ConfigDict(frozen=True)
    code: str = Field(default="", max_length=8192)
    state: str = Field(default="", max_length=1024)
    client_id: str | None = Field(default=None, max_length=512)
    error: str | None = Field(default=None, max_length=200)


def callback_parameters(request: Request) -> CallbackParameters:
    names = CallbackParameters.model_fields
    if any(len(request.query_params.getlist(name)) > 1 for name in names):
        raise HTTPException(400, "Invalid authorization callback")
    try:
        return CallbackParameters.model_validate(
            {name: request.query_params[name] for name in names if name in request.query_params}
        )
    except ValidationError:
        raise HTTPException(400, "Invalid authorization callback") from None


async def complete_authorized(
    connection: ModelConnection, settings: Settings, actor: str, callback: CallbackParameters
) -> None:
    if not isinstance(connection, PersonalConnection):
        raise PersonalAuthError(ErrorCode.INVALID_INPUT)

    def authorized() -> None:
        require_ai_admin(settings, Identity(id=actor))

    with anyio.CancelScope(shield=True):
        async with connection.repository.locked():
            saved = await connection.repository.load()
            authorized()
            try:
                updated = await connection.oauth.complete(
                    saved, callback.code, callback.state, callback.client_id, before_save=authorized
                )
                authorized()
                if updated.paused_reason is not None:
                    await connection.repository.save(
                        updated.model_copy(update={"paused_reason": None, "paused_at": None})
                    )
                    authorized()
            except HTTPException:
                current = await connection.repository.load()
                if current.generation != saved.generation:
                    await connection.repository.save(
                        current.model_copy(
                            update={
                                "credentials": None,
                                "pending": None,
                                "tested_model": None,
                                "last_test_usage": None,
                                "generation": str(uuid4()),
                            }
                        )
                    )
                raise
            connection.marker.unlink(missing_ok=True)


class Initiator(BaseModel):
    model_config = ConfigDict(frozen=True)
    actor: str
    expires_at: float
    signed: str | None = None  # what the AI gates compare, when it is not the actor


class OAuthInitiators:
    def __init__(self, directory: Path, clock: Callable[[], float] = time.time):
        self.directory = directory / "preproduction-oauth"
        self.clock = clock

    def bind(self, state: str, actor: str, signed: str | None = None) -> None:
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.directory / hashlib.sha256(state.encode()).hexdigest()
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        initiator = Initiator(actor=actor, expires_at=self.clock() + 600, signed=signed)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(initiator.model_dump_json())
            output.flush()
            os.fsync(output.fileno())

    def consume(self, state: str) -> Initiator | None:
        path = self.directory / hashlib.sha256(state.encode()).hexdigest()
        claimed = self.directory / f"claimed-{uuid4()}"
        try:
            path.rename(claimed)
        except FileNotFoundError:
            return None
        try:
            descriptor = os.open(claimed, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(descriptor, "r", encoding="utf-8") as saved:
                initiator = Initiator.model_validate_json(saved.read(4096))
            return initiator if initiator.expires_at > self.clock() else None
        finally:
            claimed.unlink(missing_ok=True)
