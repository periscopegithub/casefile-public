"""Bind runtime modules to the launcher's existing tested backend inventory."""

from hashlib import sha256
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from harbor.config import Settings


class CardFile(BaseModel):
    path: str
    bytes: int = Field(ge=0)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class CardInventory(BaseModel):
    files: tuple[CardFile, ...]


class CardBackend(BaseModel):
    inventory: CardInventory


class CardRelease(BaseModel):
    releaseId: str
    backend: CardBackend


def inventoried(settings: Settings, paths: tuple[Path, ...]) -> bool:
    """The launcher verifies the whole release; serving also rechecks requested bytes."""
    manifest = settings.assistant_card_release_manifest
    if manifest is None or not manifest.is_absolute() or manifest.name.startswith(".env"):
        return False
    if any(part.is_symlink() for part in (manifest, *manifest.parents)):
        return False
    try:
        if manifest.stat().st_size > 2_000_000:
            return False
        release = CardRelease.model_validate_json(manifest.read_bytes())
        if release.releaseId != settings.preproduction_release_id:
            return False
        root = Path(__file__).resolve().parents[3]
        inventory = {item.path: item for item in release.backend.inventory.files}
        for path in paths:
            if any(part.is_symlink() for part in (path, *path.parents)):
                return False
            relative = path.relative_to(root).as_posix()
            expected = inventory.get(relative)
            if expected is None:
                return False
            content = path.read_bytes()
            if len(content) != expected.bytes or sha256(content).hexdigest() != expected.sha256:
                return False
    except (OSError, ValueError, ValidationError):
        return False
    return True
