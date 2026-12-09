import pytest
import typer

from harbor.cli import demo_settings, serve


def test_organisation_ai_refuses_a_listener_off_this_mac(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARBOR_AUTH_MODE", "development")
    with pytest.raises(typer.BadParameter, match="Organisation AI requires a loopback listener"):
        serve(host="192.168.1.20", personal_ai=True)


def test_development_sign_in_refuses_a_listener_off_this_mac(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HARBOR_AUTH_MODE", "development")
    with pytest.raises(typer.BadParameter, match="Development authentication requires a loopback"):
        serve(host="192.168.1.20", personal_ai=False)


def test_organisation_ai_refuses_supabase_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARBOR_AUTH_MODE", "supabase")
    with pytest.raises(typer.BadParameter, match="requires local development authentication"):
        demo_settings(personal_ai=True)
