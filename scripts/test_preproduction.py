import importlib
import json
import secrets
import subprocess
import sys
from pathlib import Path

import pytest


def manifest_data(tmp_path: Path) -> dict:
    return {
        "schema_version": 1,
        "deployment_profile": "preproduction",
        "database_url": "postgresql+asyncpg://casefile_preproduction_operator:"
        + secrets.token_hex(20)
        + "@127.0.0.1:55433/casefile_preproduction_test",
        "data_dir": str(
            Path.home() / "casefile-operator-tests" / (tmp_path.name + "-preproduction")
        ),
        "backend_port": 18010,
        "web_dir": str(tmp_path / "artifact"),
        "tested_artifact_manifest": str(tmp_path / "tested.json"),
        "preproduction_release_id": "a" * 64,
        "preproduction_user_ids": ["e648136a-c314-42f1-9692-0e0b1f69f109"],
        "preproduction_admin_ids": ["e648136a-c314-42f1-9692-0e0b1f69f109"],
        "preproduction_origin": "https://casefile.test.invalid",
        "preproduction_origin_secret": secrets.token_urlsafe(32),
        "preproduction_console_origin": "http://127.0.0.1:18011",
        "supabase_url": "https://identity.test.invalid",
        "supabase_publishable_key": "sb_publishable_" + secrets.token_hex(20),
    }


def test_rejects_missing_fields(tmp_path: Path) -> None:
    # Given an incomplete explicit manifest.
    module = importlib.import_module("preproduction_manifest")
    # When parsed, then fail closed.
    with pytest.raises(ValueError):
        module.Manifest.model_validate({"schema_version": 1})


@pytest.mark.parametrize(
    "field,value",
    [
        ("backend_port", 8010),
        ("backend_port", 60206),
        ("backend_port", 18011),
        ("deployment_profile", "local"),
        ("data_dir", "relative/preproduction"),
        ("data_dir", "/tmp/preproduction/data"),  # noqa: S108 -- rejected value, never written
        ("preproduction_origin", "http://casefile.test.invalid"),
        ("preproduction_origin", "https://casefile.test.invalid/path"),
        ("preproduction_origin_secret", "short"),
        ("preproduction_console_origin", "http://localhost:18011"),
        ("preproduction_console_origin", "http://127.0.0.1:8010"),
        ("preproduction_user_ids", []),
        ("preproduction_admin_ids", ["outsider"]),
        ("database_url", "postgresql+asyncpg://harbor:harbor@127.0.0.1:55432/harbor"),
        ("supabase_publishable_key", "sb_secret_private"),
        ("unexpected", "refuse"),
    ],
)
def test_rejects_unsafe_manifest(tmp_path: Path, field: str, value: str | int | list) -> None:
    # Given one unsafe field.
    module = importlib.import_module("preproduction_manifest")
    data = manifest_data(tmp_path)
    data[field] = value
    # When parsed, then reject before launching.
    with pytest.raises(ValueError):
        module.Manifest.model_validate(data)


def test_rejects_symlink_data_root(tmp_path: Path) -> None:
    # Given a path disguised by a symlink.
    module = importlib.import_module("preproduction_manifest")
    (tmp_path / "preproduction").symlink_to(tmp_path, target_is_directory=True)
    # When parsed, then reject.
    data = manifest_data(tmp_path)
    data["data_dir"] = str(tmp_path / "preproduction" / "data")
    with pytest.raises(ValueError):
        module.Manifest.model_validate(data)


def test_manifest_loader_requires_private_regular_file(tmp_path: Path) -> None:
    # Given a world-readable manifest.
    module = importlib.import_module("preproduction_manifest")
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(manifest_data(tmp_path)))
    path.chmod(0o644)
    # When loaded, then reject.
    with pytest.raises(ValueError):
        module.load_manifest(path)


def test_settings_ignore_environment_and_dotenv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given hostile ambient settings and an unreadable-by-design dotenv sentinel.
    module = importlib.import_module("preproduction_manifest")
    runtime = importlib.import_module("preproduction_runtime")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HARBOR_DATABASE_URL", "must-not-use")
    monkeypatch.setenv("HARBOR_CLOUDFLARE_API_TOKEN", "must-not-use")
    monkeypatch.setenv("HARBOR_ASSISTANT_PROFILE", "must-not-use")
    (tmp_path / ".env").mkdir()
    manifest = module.Manifest.model_validate(manifest_data(tmp_path))
    # When constructing parent settings, then only manifest and safe defaults apply.
    settings = runtime.settings_for(manifest)
    assert settings.database_url == manifest.database_url.get_secret_value()
    assert settings.cloudflare_api_token.get_secret_value() == ""
    assert settings.assistant_profile == "default"
    assert settings.preproduction_enabled
    assert settings.preproduction_admin_ids == ("e648136a-c314-42f1-9692-0e0b1f69f109",)


def test_cli_rejects_invalid_manifest_without_echoing_secrets(tmp_path: Path) -> None:
    # Given a private manifest containing runtime secrets and an invalid port.
    data = manifest_data(tmp_path)
    data["backend_port"] = 8010
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(data))
    path.chmod(0o600)
    # When invoked through its actual CLI, then only a safe error is returned.
    result = subprocess.run(  # noqa: S603 -- this interpreter running a sibling script
        [
            sys.executable,
            "-I",
            str(Path(__file__).with_name("preproduction.py")),
            "preflight",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert data["preproduction_origin_secret"] not in result.stdout + result.stderr
    assert data["database_url"] not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


def test_serve_uses_explicit_factory_and_safe_uvicorn_transport(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given an explicit console manifest and an intercepted process-start boundary.
    import preproduction_runtime
    import uvicorn
    from preproduction_manifest import Manifest

    from harbor import main

    data = manifest_data(tmp_path)
    data["deployment_profile"] = "preproduction_console"
    manifest = Manifest.model_validate(data)
    captured = {}

    def capture_factory(settings):
        captured["settings"] = settings
        return "preproduction-app"

    def capture_run(app, **options):
        captured["app"] = app
        captured.update(options)

    monkeypatch.setattr(preproduction_runtime, "preflight", lambda manifest: None)
    monkeypatch.setattr(main, "create_app", capture_factory)
    monkeypatch.setattr(uvicorn, "run", capture_run)
    # When starting, then the selected console uses loopback with both unsafe defaults disabled.
    preproduction_runtime.serve(manifest)
    assert captured["app"] == "preproduction-app"
    assert captured["settings"].deployment_profile == "preproduction_console"
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 18011
    assert captured["proxy_headers"] is False
    assert captured["access_log"] is False


RETIRED = "grant is retired: add users with admin-add, then set Team access in Admin"


class FakeDatabase:
    """Stands in for harbor.database.Database so kit tests never connect."""

    created: list["FakeDatabase"]

    def __init__(self, settings, refuse: Exception | None = None) -> None:
        self.settings = settings
        self.refuse = refuse
        self.calls: list[str] = []

    async def verify_schema(self) -> None:
        self.calls.append("verify_schema")
        if self.refuse is not None:
            raise self.refuse

    async def close(self) -> None:
        self.calls.append("close")

    @classmethod
    def install(
        cls, monkeypatch: pytest.MonkeyPatch, refuse: Exception | None = None
    ) -> list["FakeDatabase"]:
        from harbor import database

        created: list[FakeDatabase] = []

        def build(settings) -> FakeDatabase:
            created.append(cls(settings, refuse))
            return created[-1]

        monkeypatch.setattr(database, "Database", build)
        return created


def run_kit(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 -- this interpreter running a sibling script
        [sys.executable, "-I", str(Path(__file__).with_name("preproduction.py")), *arguments],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    "arguments",
    [
        ("/nonexistent/backend.json", "e648136a-c314-42f1-9692-0e0b1f69f109", "c1", "reviewer"),
        ("e648136a-c314-42f1-9692-0e0b1f69f109", "c1", "reviewer"),
        (),
    ],
)
def test_grant_is_retired_and_reads_nothing(arguments: tuple[str, ...]) -> None:
    result = run_kit("grant", *arguments)
    assert result.returncode != 0
    assert result.stderr.strip() == RETIRED
    assert result.stdout == ""


def test_grant_is_retired_before_loading_the_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import preproduction
    from typer.testing import CliRunner

    def refuse(path: Path):
        raise AssertionError("grant must not load a manifest")

    monkeypatch.setattr(preproduction, "load_manifest", refuse)
    result = CliRunner().invoke(preproduction.app, ["grant", str(tmp_path / "m.json"), "x"])
    assert result.exit_code != 0
    assert isinstance(result.exception, preproduction.PreflightError)
    assert result.exception.reason == RETIRED


def explicit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, profile: str = "preproduction"):
    import preproduction_operations as operations
    from preproduction_manifest import Manifest

    data = manifest_data(tmp_path)
    data["deployment_profile"] = profile
    monkeypatch.setattr(operations, "validate_runtime", lambda manifest: None)
    return Manifest.model_validate(data)


def test_seed_runs_the_ontograph_loader_with_manifest_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import preproduction_operations as operations

    from harbor import ontograph_seed_load
    from harbor.ontograph_seed import SeedCounts

    manifest = explicit(tmp_path, monkeypatch)
    databases = FakeDatabase.install(monkeypatch)
    captured = []
    counts = SeedCounts(objects=165, links=200, values=407, candidates=0, evidence=815, sources=15)

    async def run_seed(settings) -> SeedCounts:
        captured.append(settings)
        return counts

    monkeypatch.setattr(ontograph_seed_load, "run_seed", run_seed)
    assert operations.seed(manifest) == counts.line()
    assert len(captured) == 1
    assert captured[0].database_url == manifest.database_url.get_secret_value()
    assert captured[0].data_dir == manifest.data_dir
    assert captured[0].deployment_profile == "preproduction"
    assert captured[0].development_token.get_secret_value() == ""
    assert databases[0].calls == ["verify_schema", "close"]


@pytest.mark.parametrize(
    "detail,reason",
    [
        ("harbor seed needs an empty database; nothing was written.", "nothing was written"),
        ("Run harbor init first", "^Run init first$"),
    ],
)
def test_seed_refusal_is_reported_and_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, detail: str, reason: str
) -> None:
    import preproduction_operations as operations

    from harbor import ontograph_seed_load

    manifest = explicit(tmp_path, monkeypatch)
    FakeDatabase.install(monkeypatch)

    async def run_seed(settings):
        raise ontograph_seed_load.SeedRefused(detail)

    monkeypatch.setattr(ontograph_seed_load, "run_seed", run_seed)
    with pytest.raises(operations.PreflightError, match=reason):
        operations.seed(manifest)
    assert not manifest.data_dir.exists()


def test_seed_refuses_a_foreign_schema_before_loading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import preproduction_operations as operations

    from harbor import ontograph_seed_load
    from harbor.database import ForeignSchema

    manifest = explicit(tmp_path, monkeypatch)
    FakeDatabase.install(monkeypatch, refuse=ForeignSchema("Casefile data"))

    async def run_seed(settings):
        raise AssertionError("seed must not run on a foreign schema")

    monkeypatch.setattr(ontograph_seed_load, "run_seed", run_seed)
    with pytest.raises(operations.PreflightError, match="schema"):
        operations.seed(manifest)


@pytest.mark.parametrize("command", ["seed", "admin_add"])
def test_seed_and_admin_add_refuse_the_console_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    import preproduction_operations as operations

    manifest = explicit(tmp_path, monkeypatch, "preproduction_console")
    databases = FakeDatabase.install(monkeypatch)
    with pytest.raises(operations.PreflightError, match="remote preproduction profile"):
        if command == "seed":
            operations.seed(manifest)
        else:
            operations.admin_add(manifest, "qa-admin", name="QA Admin")
    assert databases == []


def test_admin_add_calls_the_harbor_admin_add_function_with_manifest_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import preproduction_operations as operations

    from harbor import cli

    manifest = explicit(tmp_path, monkeypatch)
    databases = FakeDatabase.install(monkeypatch)
    captured = []

    async def add_admin(settings, staff_id, *, name, email=None, team=None) -> str:
        captured.append((settings, staff_id, name, email, team))
        return f"Created system admin {staff_id}."

    monkeypatch.setattr(cli, "add_admin", add_admin)
    message = operations.admin_add(
        manifest, "qa-admin", name="QA Admin", email="qa-admin@example.test", team="T0001"
    )
    assert message == "Created system admin qa-admin."
    settings, *arguments = captured[0]
    assert arguments == ["qa-admin", "QA Admin", "qa-admin@example.test", "T0001"]
    assert settings.database_url == manifest.database_url.get_secret_value()
    assert settings.data_dir == manifest.data_dir
    assert databases[0].calls == ["verify_schema", "close"]


def test_harbor_admin_add_command_uses_the_same_function(monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from harbor import cli

    captured = []

    async def add_admin(settings, staff_id, *, name, email=None, team=None) -> str:
        captured.append((staff_id, name, email, team))
        return "Created system admin kim."

    monkeypatch.setattr(cli, "verified", lambda settings: settings)
    monkeypatch.setattr(cli, "add_admin", add_admin)
    result = CliRunner().invoke(
        cli.app, ["admin", "add", "kim", "--name", "Kim", "--team", "T0001"]
    )
    assert result.exit_code == 0, result.output
    assert captured == [("kim", "Kim", None, "T0001")]
    assert result.output.strip() == "Created system admin kim."


def test_admin_add_refuses_before_init(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import preproduction_operations as operations

    from harbor import cli

    manifest = explicit(tmp_path, monkeypatch)
    FakeDatabase.install(monkeypatch)

    async def add_admin(settings, staff_id, *, name, email=None, team=None) -> None:
        return None

    monkeypatch.setattr(cli, "add_admin", add_admin)
    with pytest.raises(operations.PreflightError, match="^Run init first$"):
        operations.admin_add(manifest, "qa-admin", name="QA Admin")


def test_admin_add_reports_org_refusals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import preproduction_operations as operations

    from harbor import cli, org_store

    manifest = explicit(tmp_path, monkeypatch)
    FakeDatabase.install(monkeypatch)

    async def add_admin(settings, staff_id, *, name, email=None, team=None) -> None:
        raise org_store.OrgError(422, "Unknown Team")

    monkeypatch.setattr(cli, "add_admin", add_admin)
    with pytest.raises(operations.PreflightError, match="Unknown Team"):
        operations.admin_add(manifest, "qa-admin", name="QA Admin", team="T0099")


def test_admin_add_refuses_a_bad_staff_id_before_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import preproduction_operations as operations
    from preproduction_manifest import Manifest

    def runtime(manifest):
        raise AssertionError("staff id must be checked first")

    monkeypatch.setattr(operations, "validate_runtime", runtime)
    manifest = Manifest.model_validate(manifest_data(tmp_path))
    with pytest.raises(operations.PreflightError, match="[Ss]taff"):
        operations.admin_add(manifest, "not a staff id!", name="X")


@pytest.mark.parametrize(
    "arguments,expected",
    [
        (["seed"], ("seed",)),
        (
            ["admin-add", "qa-admin", "--name", "QA Admin", "--email", "qa@example.test"],
            ("admin_add", "qa-admin", "QA Admin", "qa@example.test", None),
        ),
        (
            ["admin-add", "qa-admin", "--name", "QA Admin", "--team", "T0001"],
            ("admin_add", "qa-admin", "QA Admin", None, "T0001"),
        ),
    ],
)
def test_kit_cli_exposes_seed_and_admin_add(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, arguments: list[str], expected: tuple
) -> None:
    import preproduction
    import preproduction_operations as operations
    from typer.testing import CliRunner

    path = tmp_path / "backend.json"
    calls: list[tuple] = []
    monkeypatch.setattr(preproduction, "load_manifest", lambda selected: ("manifest", selected))

    def seed(manifest) -> str:
        assert manifest == ("manifest", path)
        calls.append(("seed",))
        return "objects 165, links 200, values 407 sourced, evidence 815, sources 15"

    def admin_add(manifest, staff_id, *, name, email=None, team=None) -> str:
        assert manifest == ("manifest", path)
        calls.append(("admin_add", staff_id, name, email, team))
        return f"Created system admin {staff_id}."

    monkeypatch.setattr(operations, "seed", seed)
    monkeypatch.setattr(operations, "admin_add", admin_add)
    command, *rest = arguments
    result = CliRunner().invoke(preproduction.app, [command, str(path), *rest])
    assert result.exit_code == 0, result.output
    assert calls == [expected]
    assert result.output.strip()
