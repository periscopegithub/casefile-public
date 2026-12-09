from __future__ import annotations

import os
import re
import stat
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


class PreflightError(ValueError):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def https_origin(value: str) -> str:
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.port
        or value != f"https://{parsed.hostname}"
        or "." not in parsed.hostname
        or not re.fullmatch(r"[a-z0-9.-]+", parsed.hostname)
    ):
        raise PreflightError("An exact HTTPS hostname origin without port or path is required")
    try:
        ip_address(parsed.hostname or "")
    except ValueError:
        return value
    raise PreflightError("An HTTPS hostname is required, not an IP address")


def checkout_root(path: Path | None = None) -> Path | None:
    selected = Path(__file__).absolute() if path is None else path
    return next(
        (parent for parent in (selected, *selected.parents) if (parent / ".git").exists()),
        None,
    )


def stable_data_path(value: Path) -> Path:
    if (
        not value.is_absolute()
        or ".." in value.parts
        or "preproduction" not in value.name.lower()
        or len(value.parts) < 4
    ):
        raise PreflightError("data_dir must be an absolute, dedicated preproduction directory")
    for component in (value, *value.parents):
        if component.is_symlink():
            raise PreflightError("data_dir must not traverse symlinks")
    resolved = value.resolve()
    temporary = (
        Path("/tmp"),  # noqa: S108 -- denied storage root, never used for writes
        Path("/private/tmp"),
        Path("/private/var/folders"),
        Path("/var/folders"),
    )
    if any(resolved.is_relative_to(root) for root in temporary):
        raise PreflightError("data_dir must persist outside temporary directories")
    repository = checkout_root(resolved) or checkout_root()
    if repository is not None and (
        resolved.is_relative_to(repository) or repository.is_relative_to(resolved)
    ):
        raise PreflightError("data_dir must be outside the shared source/release tree")
    return resolved


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    schema_version: Literal[1]
    deployment_profile: Literal["preproduction", "preproduction_console"]
    database_url: SecretStr
    data_dir: Path
    web_dir: Path
    tested_artifact_manifest: Path
    preproduction_release_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    backend_port: Annotated[int, Field(strict=True, ge=1024, le=65535)]
    preproduction_user_ids: tuple[str, ...]
    preproduction_admin_ids: tuple[str, ...]
    preproduction_origin: str
    preproduction_origin_secret: SecretStr
    preproduction_console_origin: str
    supabase_url: str
    supabase_publishable_key: str

    @property
    def console_port(self) -> int:
        port = urlsplit(self.preproduction_console_origin).port
        if port is None:
            raise PreflightError("Explicit console port required")
        return port

    @property
    def listener_port(self) -> int:
        return (
            self.console_port
            if self.deployment_profile == "preproduction_console"
            else self.backend_port
        )

    @field_validator("preproduction_origin", "supabase_url")
    @classmethod
    def origins(cls, value: str) -> str:
        return https_origin(value)

    @field_validator("data_dir")
    @classmethod
    def data_path(cls, value: Path) -> Path:
        return stable_data_path(value)

    @field_validator("web_dir")
    @classmethod
    def frontend_path(cls, value: Path) -> Path:
        repository = checkout_root(value) or checkout_root()
        if (
            not value.is_absolute()
            or ".." in value.parts
            or any(part.is_symlink() for part in (value, *value.parents))
        ):
            raise PreflightError("web_dir must be an absolute directory without symlinks")
        resolved = value.resolve()
        if repository is not None and (
            resolved.is_relative_to(repository) or repository.is_relative_to(resolved)
        ):
            raise PreflightError("web_dir must be an isolated tested frontend outside the checkout")
        return resolved

    @model_validator(mode="after")
    def isolation(self) -> Self:
        source = Path(__file__).absolute()
        for part in (source, *source.parents):
            info = part.lstat()
            if (
                stat.S_ISLNK(info.st_mode)
                or info.st_uid not in {0, os.getuid()}
                or (
                    info.st_mode & 0o022
                    and not (stat.S_ISDIR(info.st_mode) and info.st_mode & stat.S_ISVTX)
                )
            ):
                raise PreflightError("Operator location must be owned and free of links")
        info = source.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise PreflightError("Operator source must be a singly linked regular file")
        selected = self.tested_artifact_manifest
        if (
            not selected.is_absolute()
            or ".." in selected.parts
            or any(part.is_symlink() for part in (selected, *selected.parents))
        ):
            raise PreflightError("Selected release manifest must be absolute and free of links")
        for left, right in (
            (self.data_dir, self.web_dir),
            (self.data_dir, source.parent),
            (self.web_dir, source.parent),
            (self.data_dir, selected.parent),
        ):
            if left.is_relative_to(right) or right.is_relative_to(left):
                raise PreflightError(
                    "Data, frontend and selected operator/release paths must be disjoint"
                )
        console = urlsplit(self.preproduction_console_origin)
        if (
            console.scheme != "http"
            or console.hostname != "127.0.0.1"
            or console.port is None
            or not 1024 <= console.port <= 65535
            or self.preproduction_console_origin != f"http://127.0.0.1:{console.port}"
        ):
            raise PreflightError("Console must be an exact http://127.0.0.1:port origin")
        if {self.backend_port, console.port} & {8010, 60206} or self.backend_port == console.port:
            raise PreflightError("Listeners must use distinct, unprotected ports")
        admitted, admins = self.preproduction_user_ids, self.preproduction_admin_ids
        if (
            not admitted
            or not admins
            or not set(admins).issubset(admitted)
            or len(set(admitted)) != len(admitted)
            or len(set(admins)) != len(admins)
            or any(str(UUID(name)) != name for name in admitted)
        ):
            raise PreflightError(
                "Explicit distinct admitted subjects and admitted administrators required"
            )
        secret = self.preproduction_origin_secret.get_secret_value()
        if not re.fullmatch(r"[\x21-\x7e]{32,512}", secret):
            raise PreflightError("Origin secret requires 32–512 printable non-space characters")
        database = urlsplit(self.database_url.get_secret_value())
        if (
            database.scheme != "postgresql+asyncpg"
            or not database.hostname
            or not database.username
            or not database.password
            or database.query
            or database.fragment
            or not re.fullmatch(r"/casefile_preproduction[a-z0-9_]*", database.path)
            or not re.fullmatch(r"casefile_preproduction[a-z0-9_]*", database.username)
        ):
            raise PreflightError("Dedicated casefile_preproduction database and role are required")
        if (
            not self.supabase_publishable_key.startswith("sb_publishable_")
            or len(self.supabase_publishable_key) < 32
            or not re.fullmatch(r"[A-Za-z0-9_-]+", self.supabase_publishable_key)
        ):
            raise PreflightError(
                "Explicit Supabase publishable key required; privileged keys rejected"
            )
        return self


def load_manifest(path: Path) -> Manifest:
    if not path.is_absolute() or any(
        part.name.startswith(".env") for part in (path, *path.parents)
    ):
        raise PreflightError("An absolute explicit JSON manifest path is required")
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise PreflightError("Manifest path must not traverse symlinks")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise PreflightError("Manifest must be a regular file")
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077
            or info.st_size > 65536
        ):
            raise PreflightError(
                "Manifest must be a private, owned, bounded regular file (mode 0600)"
            )
        return Manifest.model_validate_json(stream.read(65537))
