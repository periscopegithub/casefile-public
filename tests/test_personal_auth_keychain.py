import pytest
from keyring.errors import KeyringError

from harbor.personal_auth_types import ErrorCode, PersonalAuthError
from harbor.personal_keychain import SERVICE, KeychainStore


class FakeKeyring:
    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, account: str) -> str | None:
        return self.values.get((service, account))

    def set_password(self, service: str, account: str, value: str) -> None:
        self.values[service, account] = value

    def delete_password(self, service: str, account: str) -> None:
        del self.values[service, account]


def test_keychain_uses_explicit_macos_backend_and_harbor_service(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = FakeKeyring()
    monkeypatch.setattr("keyring.backends.macOS.Keyring", lambda: backend)
    monkeypatch.setattr("harbor.personal_keychain.sys.platform", "darwin")
    store = KeychainStore()
    store.save("owner-a", "secret-a")
    store.save("owner-b", "secret-b")
    assert backend.values[SERVICE, "owner-a"] == "secret-a"
    assert store.load("owner-a") == "secret-a"
    store.delete("owner-a")
    assert store.load("owner-a") is None
    assert store.load("owner-b") == "secret-b"


def test_keychain_fails_closed_on_unsupported_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("harbor.personal_keychain.sys.platform", "linux")
    with pytest.raises(PersonalAuthError) as error:
        KeychainStore().load("owner")
    assert error.value.code == ErrorCode.STORAGE_UNAVAILABLE


def test_keychain_error_is_sanitized(monkeypatch: pytest.MonkeyPatch) -> None:
    class LockedKeyring(FakeKeyring):
        def get_password(self, service: str, account: str) -> str | None:
            raise KeyringError("sensitive keychain details")

    monkeypatch.setattr("keyring.backends.macOS.Keyring", LockedKeyring)
    monkeypatch.setattr("harbor.personal_keychain.sys.platform", "darwin")
    with pytest.raises(PersonalAuthError) as error:
        KeychainStore().load("owner")
    assert str(error.value) == ErrorCode.STORAGE_UNAVAILABLE
    assert error.value.__suppress_context__
