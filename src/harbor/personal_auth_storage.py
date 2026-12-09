import fcntl
import hashlib
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID, uuid4

import anyio
from pydantic import ValidationError

from harbor.personal_auth_types import ErrorCode, PersonalAuthError, SavedState
from harbor.personal_keychain import CredentialStore


class PersonalRepository:
    def __init__(self, data_path: Path, owner: str, store: CredentialStore):
        self.directory = data_path.resolve() / "personal-chatgpt"
        self.account = hashlib.sha256((str(self.directory) + "\0" + owner).encode()).hexdigest()
        self.store = store

    @asynccontextmanager
    async def locked(self) -> AsyncIterator[None]:
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            descriptor = os.open(
                self.directory / "session.lock",
                os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                0o600,
            )
            with os.fdopen(descriptor, "r+b") as lock:
                with anyio.fail_after(15):
                    while True:
                        try:
                            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            break
                        except BlockingIOError:
                            await anyio.sleep(0.025)
                try:
                    yield
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)
        except TimeoutError:
            raise PersonalAuthError(ErrorCode.BUSY) from None
        except OSError:
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None

    def host_id(self) -> str:
        path = self.directory / "host-id"
        if path.exists():
            try:
                value = path.read_text(encoding="utf-8").strip()
                parsed = UUID(value.removeprefix("urn:uuid:"))
                if value != parsed.urn or parsed.version != 4:
                    raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE)
                return value
            except (OSError, ValueError):
                raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None
        value = uuid4().urn
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        return value

    async def load(self) -> SavedState:
        try:
            raw = await anyio.to_thread.run_sync(self.store.load, self.account)
            if raw is None:
                initial = SavedState()
                await self.save(initial)
                return initial
            return SavedState.model_validate_json(raw)
        except (ValidationError, OSError):
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None

    async def save(self, state: SavedState) -> None:
        try:
            await anyio.to_thread.run_sync(self.store.save, self.account, state.model_dump_json())
        except OSError:
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None
