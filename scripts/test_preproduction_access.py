import importlib
from pathlib import Path

import httpx
import pytest
from preproduction_manifest import Manifest, PreflightError
from test_preproduction import FakeDatabase, manifest_data


def test_access_module_imports_on_head() -> None:
    access = importlib.import_module("preproduction_access")
    assert callable(access.health)
    assert not hasattr(access, "grant")


def listener(manifest: Manifest, status: int, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    import preproduction_access as access

    client_type = httpx.Client
    contacted: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"http://127.0.0.1:{manifest.listener_port}/health"
        assert request.headers["origin"] == manifest.preproduction_origin
        assert (
            request.headers["x-origin-secret"]
            == manifest.preproduction_origin_secret.get_secret_value()
        )
        contacted.append(str(request.url))
        return httpx.Response(status, json="ok")

    def client(*, timeout: int, follow_redirects: bool, trust_env: bool) -> httpx.Client:
        assert timeout == 3 and not follow_redirects and not trust_env
        return client_type(transport=httpx.MockTransport(handle))

    monkeypatch.setattr(access.httpx, "Client", client)
    return contacted


@pytest.mark.parametrize("status", [200, 503])
def test_health_contacts_only_selected_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    import preproduction_access as access

    manifest = Manifest.model_validate(manifest_data(tmp_path))
    FakeDatabase.install(monkeypatch)
    listener(manifest, status, monkeypatch)
    if status == 200:
        access.health(manifest)
    else:
        with pytest.raises(PreflightError, match="unavailable"):
            access.health(manifest)


def test_health_reports_ok_for_an_ontograph_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import preproduction_access as access

    manifest = Manifest.model_validate(manifest_data(tmp_path))
    databases = FakeDatabase.install(monkeypatch)
    contacted = listener(manifest, 200, monkeypatch)
    access.health(manifest)
    assert len(databases) == 1
    assert databases[0].settings.database_url == manifest.database_url.get_secret_value()
    assert databases[0].calls == ["verify_schema", "close"]
    assert len(contacted) == 1


def test_health_refuses_a_foreign_schema_before_contacting_the_listener(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import preproduction_access as access

    from harbor.database import ForeignSchema

    manifest = Manifest.model_validate(manifest_data(tmp_path))
    databases = FakeDatabase.install(monkeypatch, refuse=ForeignSchema("Casefile data"))
    contacted = listener(manifest, 200, monkeypatch)
    with pytest.raises(PreflightError, match="schema"):
        access.health(manifest)
    assert databases[0].calls == ["verify_schema", "close"]
    assert contacted == []
