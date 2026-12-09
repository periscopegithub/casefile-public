from pydantic import SecretStr

from harbor import cli
from harbor.config import Settings


def test_default_demo_startup_blocks_configured_ai(monkeypatch) -> None:
    settings = Settings(
        nvidia_api_key=SecretStr("synthetic"), ai_provider="nvidia", nvidia_free_plan_confirmed=True
    )
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    assert cli.demo_settings().ai_available is False
    assert settings.ai_available is True


def test_explicit_online_startup_retains_existing_quota_gate(monkeypatch) -> None:
    settings = Settings(
        nvidia_api_key=SecretStr("synthetic"),
        ai_provider="nvidia",
        nvidia_free_plan_confirmed=False,
    )
    monkeypatch.setattr(cli, "Settings", lambda: settings)
    assert cli.demo_settings(offline=False).ai_available is False
