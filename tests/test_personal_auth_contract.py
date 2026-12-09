import importlib.util


def test_personal_adapter_exposes_manager_and_transport() -> None:
    # Given: the Harbor package is importable.
    # When: the application looks up its personal adapters.
    modules = [
        importlib.util.find_spec(f"harbor.{name}")
        for name in (
            "personal_auth",
            "personal_keychain",
            "personal_transport",
        )
    ]
    # Then: both adapters and the credential store are installed.
    assert all(modules)
