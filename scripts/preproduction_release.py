from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Literal

from preproduction_manifest import Manifest, PreflightError
from pydantic import BaseModel, ConfigDict, Field


class ReleaseFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    path: str
    bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Inventory(BaseModel):
    exists: Literal[True]
    files: tuple[ReleaseFile, ...]
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class Digest(BaseModel):
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class PublicConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    schemaVersion: Literal[1]
    sourceRevision: str
    publicOrigin: str
    upstreamOrigin: str
    supabaseUrl: str
    supabasePublishableKey: str


class BackendSnapshot(BaseModel):
    snapshotDir: Path
    inventory: Inventory


class TestedRelease(BaseModel):
    schemaVersion: Literal[1]
    status: Literal["verified-preproduction"]
    releaseId: str = Field(pattern=r"^[a-f0-9]{64}$")
    config: PublicConfiguration
    artifactRoot: Path
    artifact: Inventory
    backend: BackendSnapshot
    source: Digest
    tools: Digest
    checks: tuple[Literal["typecheck"], Literal["frontend-tests"], Literal["artifact-http"]]


# Finder and Explorer metadata is never source; the web hashers skip the same names.
OS_METADATA_NAMES = frozenset(
    {".DS_Store", ".Spotlight-V100", ".Trashes", ".fseventsd", ".TemporaryItems"}
    | {"Thumbs.db", "desktop.ini", "Icon\r"}
)


def is_os_metadata(path: PurePosixPath) -> bool:
    return path.name in OS_METADATA_NAMES or path.name.startswith("._")


def verify_inventory(root: Path, inventory: Inventory) -> None:
    if not root.is_absolute() or any(part.is_symlink() for part in (root, *root.parents)):
        raise PreflightError("Release root must be absolute and free of symlinks")
    names: set[str] = set()
    for item in inventory.files:
        relative = PurePosixPath(item.path)
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or "\\" in item.path
            or any(part.startswith(".env") for part in relative.parts)
            or item.path in names
        ):
            raise PreflightError("Unsafe release inventory path")
        names.add(item.path)
        path = root / item.path
        if any(part.is_symlink() for part in (path, *path.parents)):
            raise PreflightError("Linked release file")
        info = path.lstat()
        if not path.is_file() or info.st_nlink != 1 or info.st_size != item.bytes:
            raise PreflightError("Release file metadata mismatch")
        if sha256(path.read_bytes()).hexdigest() != item.sha256:
            raise PreflightError("Release file content mismatch")
    serialized = json.dumps(
        [item.model_dump() for item in inventory.files], separators=(",", ":"), ensure_ascii=False
    )
    if sha256(serialized.encode()).hexdigest() != inventory.sha256:
        raise PreflightError("Release inventory digest mismatch")


def verify_release(manifest: Manifest) -> None:
    import harbor

    path = manifest.tested_artifact_manifest
    if (
        not path.is_absolute()
        or any(part.is_symlink() for part in (path, *path.parents))
        or path.name.startswith(".env")
        or not path.is_file()
        or path.stat().st_size > 2_000_000
    ):
        raise PreflightError("Explicit tested release manifest required")
    release = TestedRelease.model_validate_json(path.read_bytes())
    configuration = release.config.model_dump_json()
    binding = {
        "source": release.source.sha256,
        "backend": release.backend.inventory.sha256,
        "configuration": sha256(configuration.encode()).hexdigest(),
        "tools": release.tools.sha256,
    }
    identity = sha256(json.dumps(binding, separators=(",", ":")).encode()).hexdigest()
    if release.releaseId != identity or identity != manifest.preproduction_release_id:
        raise PreflightError("Frontend/backend release identity mismatch")
    if (
        release.artifactRoot != manifest.web_dir
        or release.config.publicOrigin != manifest.preproduction_origin
        or release.config.supabaseUrl != manifest.supabase_url
        or release.config.supabasePublishableKey != manifest.supabase_publishable_key
    ):
        raise PreflightError("Release public configuration does not match backend manifest")
    if harbor.__file__ is None:
        raise PreflightError("Installed backend source cannot be verified")
    backend_root = Path(harbor.__file__).resolve().parents[2]
    expected_backend = {item.path for item in release.backend.inventory.files}
    actual_backend = {"pyproject.toml", "uv.lock", "web/package.json", "web/pnpm-lock.yaml"}
    for item in (backend_root / "src").rglob("*"):
        relative = item.relative_to(backend_root)
        if "__pycache__" in relative.parts or item.suffix == ".pyc":
            continue
        if item.is_symlink() or any(part.startswith(".env") for part in relative.parts):
            raise PreflightError("Unsafe backend source path")
        if item.is_file():
            actual_backend.add(relative.as_posix())

    # Older releases inventoried OS metadata; verify_inventory still checks any it lists.
    def source_only(paths: set[str]) -> set[str]:
        return {path for path in paths if not is_os_metadata(PurePosixPath(path))}

    if source_only(expected_backend) != source_only(actual_backend):
        raise PreflightError("Installed backend source inventory differs from the tested release")
    verify_inventory(backend_root, release.backend.inventory)
    verify_inventory(manifest.web_dir, release.artifact)
    expected = {item.path for item in release.artifact.files}
    actual = {
        item.relative_to(manifest.web_dir).as_posix()
        for item in manifest.web_dir.rglob("*")
        if item.is_file()
    }
    if actual != expected:
        raise PreflightError("Unexpected frontend files outside tested inventory")
