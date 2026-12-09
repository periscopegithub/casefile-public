from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from preproduction_control_contract import ControllerConfig
from test_preproduction import manifest_data


@pytest.fixture
def runtime_dir() -> Iterator[Path]:
    with TemporaryDirectory(prefix="pc- space-", dir="/private/tmp") as directory:
        yield Path(directory)


@pytest.fixture
def config_path(tmp_path: Path, runtime_dir: Path) -> Path:
    root = tmp_path.resolve()
    private = root / "Application Support"
    private.mkdir(mode=0o700)
    runtime = runtime_dir
    files = {
        "operator_script": root / "operator.py",
        "cloudflared_binary": root / "cloudflared",
        "backend_manifest": private / "backend.json",
        "console_manifest": private / "console.json",
        "tunnel_token_file": private / "tunnel-token",
    }
    data = manifest_data(root)
    data.update(backend_port=8030, preproduction_console_origin="http://127.0.0.1:8031")
    for key, path in files.items():
        path.write_text("token-sentinel" if key == "tunnel_token_file" else "placeholder")
        path.chmod(0o700 if key == "cloudflared_binary" else 0o600)
    files["backend_manifest"].write_text(json.dumps(data))
    data["deployment_profile"] = "preproduction_console"
    files["console_manifest"].write_text(json.dumps(data))
    path = private / "controller.json"
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "backend_python": str(Path(sys.executable).resolve()),
                "runtime_dir": str(runtime),
                **{k: str(v) for k, v in files.items()},
            }
        )
    )
    path.chmod(0o600)
    return path


def test_controller_contract_exists() -> None:
    # Given the manual operator entry point.
    script = Path(__file__).with_name("preproduction_control.py")
    # When locating its implementation, then the controller exists.
    assert script.is_file()


@pytest.mark.parametrize(
    "field",
    [
        "backend_python",
        "operator_script",
        "backend_manifest",
        "console_manifest",
        "cloudflared_binary",
        "tunnel_token_file",
        "runtime_dir",
    ],
)
def test_relative_inputs_refused(config_path: Path, field: str) -> None:
    from preproduction_control_contract import load_config

    data = json.loads(config_path.read_text())
    data[field] = "relative"
    config_path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_config(config_path)


@pytest.mark.parametrize("kind", ["public", "symlink", "hardlink", "empty", "oversized"])
def test_unsafe_token_refused(config_path: Path, kind: str) -> None:
    from preproduction_control_contract import load_config

    token = config_path.parent / "tunnel-token"
    if kind == "public":
        token.chmod(0o644)
    if kind == "symlink":
        target = token.with_name("target")
        token.rename(target)
        token.symlink_to(target)
    if kind == "hardlink":
        os.link(token, token.with_name("linked"))
    if kind == "empty":
        token.write_text("")
    if kind == "oversized":
        token.write_text("x" * 4097)
    with pytest.raises(ValueError):
        load_config(config_path)


def test_runtime_overlap_refused(config_path: Path) -> None:
    from preproduction_control_contract import load_config

    data = json.loads(config_path.read_text())
    data["runtime_dir"] = str(config_path.parent)
    config_path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_config(config_path)


def test_wrong_ports_refused(config_path: Path) -> None:
    from preproduction_control_contract import load_config

    path = config_path.parent / "backend.json"
    data = json.loads(path.read_text())
    data["backend_port"] = 8010
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_config(config_path)


def test_command_contract_excludes_credentials(config_path: Path) -> None:
    from preproduction_control_contract import commands, load_config

    config = load_config(config_path)
    result = commands(config)
    assert [command[3] for command in result[:3]] == ["serve", "serve", "worker"]
    assert result[3][-2:] == ["--token-file", str(config.tunnel_token_file)]
    assert all("token-sentinel" not in item for command in result for item in command)


def test_application_support_spaces_preserve_argv(config_path: Path) -> None:
    from preproduction_control_contract import commands, load_config

    config = load_config(config_path)
    result = commands(config)
    assert "Application Support" in result[0][-1]
    assert result[0][-1] == str(config.backend_manifest)
    assert result[3][-1] == str(config.tunnel_token_file)


def test_preflight_failure_launches_nothing(
    config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import preproduction_control as control
    from preproduction_control_contract import load_config

    calls: list[str] = []

    def fail(config: ControllerConfig, action: str, manifest: Path) -> None:
        calls.append(action)
        raise subprocess.CalledProcessError(1, "private-sentinel")

    monkeypatch.setattr(control, "run_operator", fail)
    with pytest.raises(control.StartupError):
        control.serve_control(config_path, load_config(config_path))
    assert calls == ["preflight"]
    assert not (config_path.parent / "controller-state.json").exists()


def test_recycled_pid_proof_refused_without_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    import preproduction_control as control
    from preproduction_control_contract import ControllerState, ProcessProof

    class Child:
        pid = 12345

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            pytest.fail("must never signal a recycled PID")

    old = ProcessProof(pid=12345, creation="old", argv_sha256="a" * 64)
    monkeypatch.setattr(control, "proof", lambda pid: old.model_copy(update={"creation": "new"}))
    with pytest.raises(ValueError):
        control.verify_children([Child()], ControllerState(processes=(old,)))


@pytest.fixture
def running(
    config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Path, list[subprocess.Popen[bytes]]]]:
    import preproduction_control as control
    from preproduction_control_contract import load_config

    ready = threading.Event()
    children: list[subprocess.Popen[bytes]] = []
    errors: list[Exception] = []
    command = [
        str(Path(sys.executable).resolve()),
        "-I",
        "-c",
        "import signal;signal.alarm(60);signal.pause()",
    ]
    monkeypatch.setattr(control, "commands", lambda config: (command,) * 4)
    monkeypatch.setattr(control, "check_connector", lambda config: None)
    monkeypatch.setattr(control, "run_operator", lambda config, action, manifest: None)
    monkeypatch.setattr(control.typer, "echo", lambda *args, **kwargs: ready.set())
    original = control.launch

    def launch(config: ControllerConfig, argv: list[str]) -> subprocess.Popen[bytes]:
        child = original(config, argv)
        children.append(child)
        return child

    monkeypatch.setattr(control, "launch", launch)

    def run() -> None:
        try:
            control.serve_control(config_path, load_config(config_path))
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            errors.append(exc)
            ready.set()

    thread = threading.Thread(target=run)
    thread.start()
    assert ready.wait(10)
    assert not errors
    try:
        yield config_path, children
    finally:
        try:
            if any(child.returncode is None for child in children):
                control.request_control(config_path, b"stop")
        finally:
            for child in children:
                control.terminate_owned(child)
            thread.join(10)
        assert not thread.is_alive()
        assert not errors


def test_manual_stop_terminates_only_owned_small_children(
    running: tuple[Path, list[subprocess.Popen[bytes]]],
) -> None:
    import preproduction_control as control

    path, children = running
    control.request_control(path, b"stop")
    assert len(children) == 4
    assert all(child.returncode is not None for child in children)


def test_health_checks_live_processes(running: tuple[Path, list[subprocess.Popen[bytes]]]) -> None:
    import preproduction_control as control

    path, children = running
    control.request_control(path, b"health")
    assert all(child.poll() is None for child in children)


def test_cli_redacts_bad_config(config_path: Path) -> None:
    config_path.write_text('{"private-secret-sentinel": "must-not-print"}')
    result = subprocess.run(  # noqa: S603 -- this interpreter running a sibling script
        [
            sys.executable,
            "-I",
            str(Path(__file__).with_name("preproduction_control.py")),
            "start",
            str(config_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "must-not-print" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


SLEEPER = [
    str(Path(sys.executable).resolve()),
    "-I",
    "-c",
    "import signal;signal.alarm(60);signal.pause()",
]


def start_failure(config_path: Path) -> str:
    import preproduction_control as control
    from preproduction_control_contract import load_config

    with pytest.raises(control.StartupError) as failure:
        control.serve_control(config_path, load_config(config_path))
    assert not (config_path.parent / "controller-state.json").exists()
    assert "sentinel" not in failure.value.reason
    return failure.value.reason


@pytest.mark.parametrize(
    ("raised", "failing", "message"),
    [
        (
            subprocess.CalledProcessError(1, "private-sentinel"),
            "backend.json",
            "Startup stopped: preflight failed for the backend manifest. Nothing was started.",
        ),
        (
            subprocess.CalledProcessError(1, "private-sentinel"),
            "console.json",
            "Startup stopped: preflight failed for the console manifest. Nothing was started.",
        ),
        (
            subprocess.TimeoutExpired("private-sentinel", 30),
            "backend.json",
            "Startup stopped: preflight for the backend manifest did not finish within 30 seconds."
            " Nothing was started.",
        ),
    ],
)
def test_preflight_failure_names_the_step(
    config_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    raised: Exception,
    failing: str,
    message: str,
) -> None:
    import preproduction_control as control

    # Given a preflight that fails or hangs for one manifest.
    def preflight(config: ControllerConfig, action: str, manifest: Path) -> None:
        if manifest.name == failing:
            raise raised

    monkeypatch.setattr(control, "run_operator", preflight)
    monkeypatch.setattr(control, "launch", lambda config, argv: pytest.fail("launched a child"))
    # When starting, then the message names the step and nothing is launched.
    assert start_failure(config_path) == message


@pytest.mark.parametrize(
    ("raised", "message"),
    [
        (
            subprocess.CalledProcessError(1, "private-connector-sentinel"),
            "Startup stopped: the connector check failed. Nothing was started.",
        ),
        (
            subprocess.TimeoutExpired("private-connector-sentinel", 10),
            "Startup stopped: the connector check did not finish within 10 seconds."
            " Nothing was started.",
        ),
    ],
)
def test_connector_failure_names_the_step(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, raised: Exception, message: str
) -> None:
    import preproduction_control as control

    def connector(config: ControllerConfig) -> None:
        raise raised

    monkeypatch.setattr(control, "run_operator", lambda config, action, manifest: None)
    monkeypatch.setattr(control, "check_connector", connector)
    monkeypatch.setattr(control, "launch", lambda config, argv: pytest.fail("launched a child"))
    assert start_failure(config_path) == message


@pytest.mark.parametrize(
    ("exiting", "name"), [(0, "API (8030)"), (1, "console (8031)"), (2, "worker"), (3, "connector")]
)
def test_child_exit_names_the_child(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, exiting: int, name: str
) -> None:
    import preproduction_control as control
    from preproduction_control_contract import expected_argv

    # Given four children, of which one exits as soon as it is launched.
    commands = tuple([*SLEEPER, str(index)] for index in range(4))
    launched: list[subprocess.Popen[bytes]] = []
    original = control.launch

    def launch(config: ControllerConfig, argv: list[str]) -> subprocess.Popen[bytes]:
        child = original(config, argv)
        launched.append(child)
        if len(launched) - 1 == exiting:
            control.terminate_owned(child)
        return child

    monkeypatch.setattr(control, "commands", lambda config: commands)
    monkeypatch.setattr(control, "check_connector", lambda config: None)
    monkeypatch.setattr(control, "run_operator", lambda config, action, manifest: None)
    monkeypatch.setattr(control, "launch", launch)
    assert expected_argv(commands[0]) != expected_argv(commands[1])
    # When starting, then the message names that child and no child is left running.
    assert start_failure(config_path) == (
        f"Startup stopped: the {name} exited during startup. No managed process was left running."
    )
    assert len(launched) == exiting + 1
    assert all(child.poll() is not None for child in launched)


@pytest.mark.parametrize(
    ("raised", "failing", "message"),
    [
        (
            subprocess.CalledProcessError(1, "private-sentinel"),
            "backend.json",
            "Startup stopped: the API (8030) did not pass its health check within 0.2 seconds."
            " No managed process was left running.",
        ),
        (
            subprocess.CalledProcessError(1, "private-sentinel"),
            "console.json",
            "Startup stopped: the console (8031) did not pass its health check within 0.2 seconds."
            " No managed process was left running.",
        ),
        (
            subprocess.TimeoutExpired("private-sentinel", 30),
            "backend.json",
            "Startup stopped: the API (8030) health check did not respond within 30 seconds."
            " No managed process was left running.",
        ),
    ],
)
def test_startup_health_failure_names_the_step(
    config_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    raised: Exception,
    failing: str,
    message: str,
) -> None:
    import preproduction_control as control

    # Given running children whose health check keeps failing, or hangs, for one manifest
    # (with the 30-second startup deadline shortened).
    launched: list[subprocess.Popen[bytes]] = []
    original = control.launch

    def launch(config: ControllerConfig, argv: list[str]) -> subprocess.Popen[bytes]:
        child = original(config, argv)
        launched.append(child)
        return child

    def operator(config: ControllerConfig, action: str, manifest: Path) -> None:
        if action == "health" and manifest.name == failing:
            raise raised

    monkeypatch.setattr(control, "commands", lambda config: (SLEEPER,) * 4)
    monkeypatch.setattr(control, "check_connector", lambda config: None)
    monkeypatch.setattr(control, "run_operator", operator)
    monkeypatch.setattr(control, "launch", launch)
    monkeypatch.setattr(control, "STARTUP_HEALTH_SECONDS", 0.2)
    try:
        # When starting, then the message names the step and every child is stopped.
        assert start_failure(config_path) == message
        assert len(launched) == 4
        assert all(child.poll() is not None for child in launched)
    finally:
        for child in launched:
            control.terminate_owned(child)


def test_cli_prints_startup_step_and_redacts_anything_else(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import preproduction_control as control
    from preproduction_manifest import PreflightError

    # Given a start that stops at a known step.
    def stopped() -> None:
        raise control.StartupError(
            "Startup stopped: the connector check failed. Nothing was started."
        )

    monkeypatch.setattr(control, "app", stopped)
    with pytest.raises(SystemExit) as code:
        control.main()
    # Then that step is printed as it is.
    assert code.value.code == 1
    assert capsys.readouterr().err.strip() == (
        "Startup stopped: the connector check failed. Nothing was started."
    )

    # Given any other failure, then only the generic message is printed.
    def unexpected() -> None:
        raise PreflightError("private-secret-sentinel")

    monkeypatch.setattr(control, "app", unexpected)
    with pytest.raises(SystemExit):
        control.main()
    err = capsys.readouterr().err
    assert "private-secret-sentinel" not in err
    assert err.strip() == (
        "Controller failed or refused; inspect private configuration and process state."
    )


def test_cli_start_prints_the_failed_preflight(config_path: Path) -> None:
    # Given a configuration whose operator script cannot run, so the real preflight fails.
    result = subprocess.run(  # noqa: S603 -- this interpreter running a sibling script
        [
            sys.executable,
            "-I",
            str(Path(__file__).with_name("preproduction_control.py")),
            "start",
            str(config_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    # Then start names the step, with no traceback, path or token.
    assert result.returncode == 1
    assert result.stderr.strip() == (
        "Startup stopped: preflight failed for the backend manifest. Nothing was started."
    )
    assert "token-sentinel" not in result.stdout + result.stderr
    assert not (config_path.parent / "controller-state.json").exists()
