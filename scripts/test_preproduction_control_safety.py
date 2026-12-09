from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import preproduction_control as control
import pytest
from preproduction_control_contract import ControllerConfig, expected_argv, load_config, proof
from test_preproduction_control import config_path as config_path
from test_preproduction_control import running as running
from test_preproduction_control import runtime_dir as runtime_dir


def test_startup_failure_rolls_back_only_new_children(
    config_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    children: list[subprocess.Popen[bytes]] = []
    actions: list[str] = []
    command = [
        str(Path(sys.executable).resolve()),
        "-I",
        "-c",
        "import signal;signal.alarm(60);signal.pause()",
    ]
    original = control.launch
    monkeypatch.setattr(control, "commands", lambda config: (command,) * 4)
    monkeypatch.setattr(control, "check_connector", lambda config: None)

    def record(config: ControllerConfig, action: str, manifest: Path) -> None:
        actions.append(action)

    def launch(config: ControllerConfig, argv: list[str]) -> subprocess.Popen[bytes]:
        assert actions == ["preflight", "preflight"]
        if len(children) == 2:
            raise OSError("startup-test-sentinel")
        child = original(config, argv)
        children.append(child)
        return child

    monkeypatch.setattr(control, "run_operator", record)
    monkeypatch.setattr(control, "launch", launch)
    unrelated = original(load_config(config_path), command)
    try:
        with pytest.raises(OSError):
            control.serve_control(config_path, load_config(config_path))
        assert len(children) == 2
        assert all(child.returncode is not None for child in children)
        assert unrelated.poll() is None
        assert not (config_path.parent / "controller-state.json").exists()
    finally:
        control.terminate_owned(unrelated)
        for child in children:
            control.terminate_owned(child)


def test_changed_argv_refuses_stop(
    running: tuple[Path, list[subprocess.Popen[bytes]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, children = running
    original = control.proof
    monkeypatch.setattr(
        control, "proof", lambda pid: original(pid).model_copy(update={"argv_sha256": "b" * 64})
    )
    try:
        with pytest.raises(ValueError):
            control.request_control(path, b"stop")
        assert all(child.poll() is None for child in children)
    finally:
        monkeypatch.setattr(control, "proof", original)


def test_tampered_state_refuses_stop(
    running: tuple[Path, list[subprocess.Popen[bytes]]],
) -> None:
    path, children = running
    state = path.parent / "controller-state.json"
    original = state.read_text()
    state.write_text('{"schema_version":1,"processes":[]}')
    try:
        with pytest.raises(ValueError):
            control.request_control(path, b"stop")
        assert all(child.poll() is None for child in children)
    finally:
        state.write_text(original)


def test_failed_local_health_keeps_children(
    running: tuple[Path, list[subprocess.Popen[bytes]]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path, children = running
    original = control.run_operator

    def failed(config: ControllerConfig, action: str, manifest: Path) -> None:
        raise subprocess.CalledProcessError(1, "credential-sentinel")

    monkeypatch.setattr(control, "run_operator", failed)
    try:
        with pytest.raises(ValueError):
            control.request_control(path, b"health")
        assert all(child.poll() is None for child in children)
    finally:
        monkeypatch.setattr(control, "run_operator", original)


def test_stale_state_never_launches_or_signals(
    config_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = config_path.parent / "controller-state.json"
    state.write_text('{"schema_version":1,"processes":[]}')
    state.chmod(0o600)

    def forbidden(config: ControllerConfig, argv: list[str]) -> subprocess.Popen[bytes]:
        pytest.fail("stale state cannot authorize a launch")

    monkeypatch.setattr(control, "launch", forbidden)
    with pytest.raises(ValueError):
        control.serve_control(config_path, load_config(config_path))
    assert state.exists()


def test_orphan_state_refuses_stop(config_path: Path) -> None:
    state = config_path.parent / "controller-state.json"
    state.write_text('{"schema_version":1,"processes":[]}')
    state.chmod(0o600)
    with pytest.raises(OSError):
        control.request_control(config_path, b"stop")


def test_symlink_interpreter_not_silently_resolved(config_path: Path) -> None:
    config = load_config(config_path)
    link = config_path.parent / "python"
    link.symlink_to(config.backend_python)
    config_path.write_text(config.model_copy(update={"backend_python": link}).model_dump_json())
    with pytest.raises(ValueError):
        load_config(config_path)


def test_connector_preflight_failure_launches_nothing(
    config_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actions: list[str] = []
    monkeypatch.setattr(
        control, "run_operator", lambda config, action, manifest: actions.append(action)
    )

    def fail(config: ControllerConfig) -> None:
        raise subprocess.CalledProcessError(1, "private-connector-sentinel")

    monkeypatch.setattr(control, "check_connector", fail)
    with pytest.raises(control.StartupError):
        control.serve_control(config_path, load_config(config_path))
    assert actions == ["preflight", "preflight"]
    assert not (config_path.parent / "controller-state.json").exists()


def test_dotenv_path_refused_before_read(config_path: Path) -> None:
    config = load_config(config_path)
    dotenv = config_path.parent / ".env"
    dotenv.write_text("must-never-use")
    dotenv.chmod(0o600)
    config_path.write_text(
        config.model_copy(update={"tunnel_token_file": dotenv}).model_dump_json()
    )
    with pytest.raises(ValueError):
        load_config(config_path)


def test_real_ps_proof_preserves_application_support_argument(config_path: Path) -> None:
    command = [
        str(Path(sys.executable).resolve()),
        "-I",
        "-c",
        "import signal;signal.alarm(60);signal.pause()",
        str(config_path),
    ]
    child = control.launch(load_config(config_path), command)
    try:
        assert proof(child.pid).argv_sha256 == expected_argv(command)
    finally:
        control.terminate_owned(child)
