#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11,<3.14"
# dependencies = ["pydantic>=2.13.4,<3", "typer>=0.15,<1"]
# ///
# ─── How to run ───
# Use the tested Python: ABS_PYTHON -I preproduction_control.py start ABS_CONFIG_JSON
# Start stays in the foreground; use stop/health ABS_CONFIG_JSON in another terminal.
# Backup stays explicit: ABS_PYTHON -I preproduction.py backup ABS_MANIFEST ABS_DEST --quiesced
# ──────────────────
from __future__ import annotations

import fcntl
import os
import signal
import socket
import stat
import subprocess
import sys
import time
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from types import FrameType
from typing import Final

if __name__ == "__main__":
    if not sys.flags.isolated:
        os.execve(  # noqa: S606 -- fixed interpreter, literal isolation flag, clean environment
            sys.executable,
            [sys.executable, "-I", str(Path(__file__).resolve()), *sys.argv[1:]],
            {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"},
        )
    os.environ.clear()
    os.environ.update({"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"})
    os.umask(0o077)
sys.path.insert(0, str(Path(__file__).resolve().parent))

import typer  # noqa: E402 -- isolated environment before dependency imports
from preproduction_control_contract import (  # noqa: E402
    ENVIRONMENT,
    ChildIdentity,
    ControllerConfig,
    ControllerState,
    ProcessProof,
    check_path,
    commands,
    expected_argv,
    load_config,
    operator,
    proof,
    read_private,
)
from preproduction_manifest import PreflightError  # noqa: E402

app: Final = typer.Typer(pretty_exceptions_enable=False, pretty_exceptions_show_locals=False)
STARTUP_HEALTH_SECONDS: Final[float] = 30
MANIFEST_NAMES: Final = ("backend", "console")
CHILD_NAMES: Final = ("API (8030)", "console (8031)", "worker", "connector")


class StartupError(PreflightError):
    """A startup step failed. The message is fixed text naming only the step, so it is printed."""


def run_operator(config: ControllerConfig, action: str, manifest: Path) -> None:
    subprocess.run(  # noqa: S603 -- explicit validated binaries, credentials only in manifest
        operator(config, action, manifest),
        check=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=config.runtime_dir,
        env={**ENVIRONMENT, "HOME": str(config.runtime_dir)},
    )


def terminate_owned(child: subprocess.Popen[bytes]) -> None:
    # Unreaped children retain their PID; never signal persisted PIDs or process groups.
    if child.poll() is not None:
        return
    child.terminate()
    try:
        child.wait(timeout=10)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=10)


def check_connector(config: ControllerConfig) -> None:
    result = subprocess.run(  # noqa: S603 -- local help only; clean environment and captured output
        [str(config.cloudflared_binary), "tunnel", "--config", "/dev/null", "run", "--help"],
        check=True,
        timeout=10,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        cwd=config.runtime_dir,
        env={**ENVIRONMENT, "HOME": str(config.runtime_dir)},
    )
    if b"--token-file" not in result.stdout:
        raise PreflightError("Selected connector lacks token-file support")


def launch(config: ControllerConfig, command: list[str]) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603 -- explicit commands, clean environment
        command,
        cwd=config.runtime_dir,
        env={**ENVIRONMENT, "HOME": str(config.runtime_dir)},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def verify_children(children: Sequence[ChildIdentity], state: ControllerState) -> None:
    if len(children) != len(state.processes):
        raise PreflightError("Process state mismatch; stop refused")
    for child, record in zip(children, state.processes, strict=True):
        if child.pid != record.pid or child.poll() is not None or proof(child.pid) != record:
            raise PreflightError("Process identity mismatch; stop refused")


def serve_control(config_path: Path, config: ControllerConfig) -> None:
    state_path = config_path.parent / "controller-state.json"
    socket_path = config.runtime_dir / "controller.sock"
    lock_path = config_path.parent / "controller.lock"
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "rb") as lock:
        check_path(lock_path, private=True)
        info = os.fstat(lock.fileno())
        if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
            raise PreflightError("Controller lock must be singly linked")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (
            state_path.exists()
            or state_path.is_symlink()
            or socket_path.exists()
            or socket_path.is_symlink()
        ):
            raise PreflightError("Existing controller state requires operator review")
        manifests = (config.backend_manifest, config.console_manifest)
        for name, manifest in zip(MANIFEST_NAMES, manifests, strict=True):
            try:
                run_operator(config, "preflight", manifest)
            except subprocess.TimeoutExpired:
                raise StartupError(
                    f"Startup stopped: preflight for the {name} manifest did not finish within"
                    " 30 seconds. Nothing was started."
                ) from None
            except subprocess.CalledProcessError:
                raise StartupError(
                    f"Startup stopped: preflight failed for the {name} manifest."
                    " Nothing was started."
                ) from None
        try:
            check_connector(config)
        except subprocess.TimeoutExpired:
            raise StartupError(
                "Startup stopped: the connector check did not finish within 10 seconds."
                " Nothing was started."
            ) from None
        except (subprocess.CalledProcessError, OSError, PreflightError):
            raise StartupError(
                "Startup stopped: the connector check failed. Nothing was started."
            ) from None
        children: list[subprocess.Popen[bytes]] = []
        records: list[ProcessProof] = []
        with closing(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)) as server:
            server.bind(str(socket_path))
            socket_path.chmod(0o600)
            server.listen(1)
            server.settimeout(1)
            try:
                for name, command in zip(CHILD_NAMES, commands(config), strict=True):
                    child = launch(config, command)
                    children.append(child)
                    deadline = time.monotonic() + 5
                    while True:
                        if child.poll() is not None:
                            raise StartupError(
                                f"Startup stopped: the {name} exited during startup."
                                " No managed process was left running."
                            )
                        record = proof(child.pid)
                        if record.argv_sha256 == expected_argv(command):
                            records.append(record)
                            break
                        if time.monotonic() >= deadline:
                            raise PreflightError("Child argv proof unavailable")
                        time.sleep(0.02)
                state = ControllerState(processes=tuple(records))
                for name, manifest in zip(CHILD_NAMES[:2], manifests, strict=True):
                    deadline = time.monotonic() + STARTUP_HEALTH_SECONDS
                    while True:
                        verify_children(children, state)
                        try:
                            run_operator(config, "health", manifest)
                            break
                        except subprocess.TimeoutExpired:
                            raise StartupError(
                                f"Startup stopped: the {name} health check did not respond"
                                " within 30 seconds. No managed process was left running."
                            ) from None
                        except subprocess.CalledProcessError:
                            if time.monotonic() >= deadline:
                                raise StartupError(
                                    f"Startup stopped: the {name} did not pass its health check"
                                    f" within {STARTUP_HEALTH_SECONDS:g} seconds."
                                    " No managed process was left running."
                                ) from None
                            time.sleep(0.1)
                descriptor = os.open(
                    state_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
                )
                with os.fdopen(descriptor, "w") as stream:
                    stream.write(state.model_dump_json())
                typer.echo(
                    "Started API8030, console8031, worker and connector; keep this terminal open."
                )
                while True:
                    if any(child.poll() is not None for child in children):
                        raise PreflightError("Managed child exited; remaining children stopped")
                    try:
                        connection, _ = server.accept()
                    except TimeoutError:
                        continue
                    with connection:
                        connection.settimeout(5)
                        request = connection.recv(16)
                        try:
                            saved = ControllerState.model_validate_json(read_private(state_path))
                            if saved != state:
                                raise PreflightError("Controller state changed")
                            verify_children(children, saved)
                            if request == b"stop":
                                for child in reversed(children):
                                    terminate_owned(child)
                                connection.sendall(b"stopped")
                                return
                            if request != b"health":
                                raise PreflightError("Unsupported control request")
                            for manifest in (config.backend_manifest, config.console_manifest):
                                run_operator(config, "health", manifest)
                            connection.sendall(b"healthy-local")
                        except (ValueError, OSError, subprocess.SubprocessError):
                            connection.sendall(b"refused")
            finally:
                for child in reversed(children):
                    terminate_owned(child)
                socket_path.unlink(missing_ok=True)
                state_path.unlink(missing_ok=True)


def request_control(config_path: Path, action: bytes) -> None:
    config = load_config(config_path)
    state_path = config_path.parent / "controller-state.json"
    ControllerState.model_validate_json(read_private(state_path))
    socket_path = config.runtime_dir / "controller.sock"
    check_path(socket_path, private=True)
    with closing(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)) as client:
        client.settimeout(75)
        client.connect(str(socket_path))
        client.sendall(action)
        response = client.recv(32)
    if response not in {b"stopped", b"healthy-local"}:
        raise PreflightError("Controller refused; identity or local health unverified")
    typer.echo(response.decode() + "; cloud connectivity and AI readiness are unverified.")


@app.command()
def start(config: Path) -> None:
    """Manually run four children in the foreground; no automatic restart."""
    serve_control(config, load_config(config))


@app.command()
def stop(config: Path) -> None:
    """Ask the owning controller to stop its proven children."""
    request_control(config, b"stop")


@app.command()
def health(config: Path) -> None:
    """Check process proofs and both local operator health endpoints."""
    request_control(config, b"health")


def main() -> None:
    try:
        app()
    except StartupError as error:
        typer.echo(error.reason, err=True)
        raise SystemExit(1) from None
    except Exception:  # noqa: BLE001 -- redact CLI errors; # noqa: BROAD_EXCEPT_OK
        typer.echo(
            "Controller failed or refused; inspect private configuration and process state.",
            err=True,
        )
        raise SystemExit(1) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":

    def interrupt(signum: int, frame: FrameType | None) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupt)
    main()
