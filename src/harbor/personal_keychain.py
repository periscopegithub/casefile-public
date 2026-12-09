import sys
from typing import Final, Protocol

from harbor.personal_auth_types import ErrorCode, PersonalAuthError

SERVICE: Final = "Harbor Ledger Personal ChatGPT"


class CredentialStore(Protocol):
    def load(self, account: str) -> str | None: ...

    def save(self, account: str, value: str) -> None: ...

    def delete(self, account: str) -> None: ...


class KeychainStore:
    def load(self, account: str) -> str | None:
        try:
            from keyring.backends.macOS import Keyring
            from keyring.errors import KeyringError
        except ImportError:
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None
        if sys.platform != "darwin":
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE)
        try:
            return Keyring().get_password(SERVICE, account)
        except KeyringError:
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None

    def save(self, account: str, value: str) -> None:
        try:
            from keyring.backends.macOS import Keyring
            from keyring.errors import KeyringError
        except ImportError:
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None
        if sys.platform != "darwin":
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE)
        try:
            Keyring().set_password(SERVICE, account, value)
        except KeyringError:
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None

    def delete(self, account: str) -> None:
        if self.load(account) is None:
            return
        try:
            from keyring.backends.macOS import Keyring
            from keyring.errors import KeyringError
        except ImportError:
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None
        try:
            Keyring().delete_password(SERVICE, account)
        except KeyringError:
            raise PersonalAuthError(ErrorCode.STORAGE_UNAVAILABLE) from None
