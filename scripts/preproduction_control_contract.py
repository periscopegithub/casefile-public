from __future__ import annotations

import hashlib
import os
import stat
import subprocess
from pathlib import Path
from typing import Final, Literal, Protocol

from preproduction_manifest import PreflightError, checkout_root, load_manifest
from pydantic import BaseModel, ConfigDict, Field


class ControllerConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    schema_version: Literal[1]
    backend_python: Path
    operator_script: Path
    backend_manifest: Path
    console_manifest: Path
    cloudflared_binary: Path
    tunnel_token_file: Path
    runtime_dir: Path


class ProcessProof(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True, hide_input_in_errors=True)
    pid: int = Field(gt=1)
    creation: str
    argv_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class ControllerState(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)
    schema_version: Literal[1] = 1
    processes: tuple[ProcessProof, ...]


ENVIRONMENT: Final = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8"}


class ChildIdentity(Protocol):
    pid: int

    def poll(self) -> int | None: ...


def check_path(path: Path, private: bool = False) -> None:
    if (
        not path.is_absolute()
        or ".." in path.parts
        or any(part.name.startswith(".env") for part in (path, *path.parents))
    ):
        raise PreflightError("Absolute paths without traversal required")
    for part in (path, *path.parents):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid not in {0, os.getuid()}:
            raise PreflightError("Owned paths without symlinks required")
        if info.st_mode & 0o022 and not info.st_mode & stat.S_ISVTX:
            raise PreflightError("Path ancestors must resist writes by other users")
    info = path.lstat()
    if private and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise PreflightError("Private paths must be owned by this user and owner-only")


def read_private(path: Path) -> bytes:
    check_path(path, private=True)
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > 65536
        ):
            raise PreflightError("Private input must be a bounded, singly linked regular file")
        return stream.read(65537)


def load_config(path: Path) -> ControllerConfig:
    check_path(path.parent, private=True)
    config = ControllerConfig.model_validate_json(read_private(path))
    executables = (config.backend_python, config.cloudflared_binary)
    for item in (*executables, config.operator_script):
        check_path(item)
        if not item.is_file() or item.stat().st_nlink != 1:
            raise PreflightError("Explicit executable and operator regular files required")
    if any(not os.access(item, os.X_OK) for item in executables):
        raise PreflightError("Selected binaries must be executable")
    check_path(config.runtime_dir, private=True)
    if not config.runtime_dir.is_dir():
        raise PreflightError("Existing private runtime directory required")
    for item in (config.backend_manifest, config.console_manifest, config.tunnel_token_file):
        read_private(item)
    token = read_private(config.tunnel_token_file).strip()
    if not 1 <= len(token) <= 4096 or any(byte < 33 or byte > 126 for byte in token):
        raise PreflightError("A bounded nonempty printable tunnel token file is required")
    paths = (
        path,
        *executables,
        config.operator_script,
        config.backend_manifest,
        config.console_manifest,
        config.tunnel_token_file,
    )
    if len({(item.stat().st_dev, item.stat().st_ino) for item in paths}) != len(paths):
        raise PreflightError("Controller inputs must be distinct files")
    backend, console = (
        load_manifest(config.backend_manifest),
        load_manifest(config.console_manifest),
    )
    if (
        backend.deployment_profile != "preproduction"
        or console.deployment_profile != "preproduction_console"
        or backend.backend_port != 8030
        or backend.console_port != 8031
        or backend.model_copy(update={"deployment_profile": "preproduction_console"}) != console
    ):
        raise PreflightError("Matching explicit API8030 and console8031 manifests required")
    repository = checkout_root(config.runtime_dir) or checkout_root(Path(__file__).absolute())
    if len(os.fsencode(config.runtime_dir / "controller.sock")) > 103:
        raise PreflightError("Runtime path is too long for a private Unix socket")
    protected = (
        path.parent,
        *paths,
        config.operator_script.parent,
        Path(__file__).absolute().parent,
        backend.tested_artifact_manifest.parent,
        backend.data_dir,
        backend.web_dir,
    )
    for item in (*protected, *((repository,) if repository is not None else ())):
        if item.is_relative_to(config.runtime_dir) or config.runtime_dir.is_relative_to(item):
            raise PreflightError("Runtime must be disjoint from config, inputs, data and release")
    return config


def operator(config: ControllerConfig, action: str, manifest: Path) -> list[str]:
    return [str(config.backend_python), "-I", str(config.operator_script), action, str(manifest)]


def commands(config: ControllerConfig) -> tuple[list[str], ...]:
    return (
        operator(config, "serve", config.backend_manifest),
        operator(config, "serve", config.console_manifest),
        operator(config, "worker", config.backend_manifest),
        [
            str(config.cloudflared_binary),
            "tunnel",
            "--config",
            "/dev/null",
            "--no-autoupdate",
            "run",
            "--token-file",
            str(config.tunnel_token_file),
        ],
    )


def proof(pid: int) -> ProcessProof:
    result = subprocess.run(  # noqa: S603 -- fixed local ps; captured output never emitted
        ["/bin/ps", "-ww", "-p", str(pid), "-o", "uid=", "-o", "lstart=", "-o", "command="],
        capture_output=True,
        text=True,
        check=True,
        timeout=5,
        env=ENVIRONMENT,
    )
    fields = result.stdout.strip().split(None, 6)
    if len(fields) != 7 or fields[0] != str(os.getuid()):
        raise PreflightError("Process identity unavailable")
    return ProcessProof(
        pid=pid,
        creation=" ".join(fields[1:6]),
        argv_sha256=hashlib.sha256(fields[6].encode()).hexdigest(),
    )


def expected_argv(command: list[str]) -> str:
    return hashlib.sha256(" ".join(command).encode()).hexdigest()
