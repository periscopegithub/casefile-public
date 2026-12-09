"""Read-only card assets: reviewed package files, never request-supplied paths."""

from hashlib import sha256
from pathlib import Path
from typing import Final, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from harbor.assistant.card_inventory import inventoried
from harbor.assistant.runtime import Assistant, assistant_for
from harbor.config import Settings

ROOT: Final = Path(__file__).with_name("tool_plugins")


class CardManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str
    role: Literal["tool"]
    version: str
    card: Literal["card.js"]
    supported_tool_versions: tuple[str, ...] = Field(min_length=1)


class CardAsset(BaseModel):
    model_config = ConfigDict(frozen=True)
    id: str
    version: str
    supported_tool_versions: tuple[str, ...]
    sha256: str
    content: bytes


def card_asset(
    settings: Settings, row_id: str, assistant: Assistant | None = None
) -> CardAsset | None:
    entry = next(
        (
            entry
            for entry in (assistant or assistant_for(settings)).mounted
            if entry.row.id == row_id
        ),
        None,
    )
    if entry is None or entry.plugin.role != "tool":
        return None
    directories = tuple(sorted(ROOT.iterdir()))
    if settings.assistant_allow_installed_cards and not settings.preproduction_enabled:
        directories += settings.assistant_installed_card_directories
    for directory in directories:
        if not directory.is_dir() or any(
            part.is_symlink() for part in (directory, *directory.parents)
        ):
            continue
        manifest_path, card_path = directory / "plugin.yml", directory / "card.js"
        if not manifest_path.is_file() or not card_path.is_file():
            continue
        if manifest_path.is_symlink() or card_path.is_symlink():
            continue
        try:
            manifest = CardManifest.model_validate(yaml.safe_load(manifest_path.read_bytes()))
        except (ValidationError, yaml.YAMLError):
            continue
        if manifest.id != entry.plugin.name or manifest.version != entry.plugin.version:
            continue
        if settings.preproduction_enabled and not inventoried(
            settings, (manifest_path, card_path, directory / "card.tsx", directory / "tool.py")
        ):
            return None
        content = card_path.read_bytes()
        return CardAsset(
            id=row_id,
            version=manifest.version,
            supported_tool_versions=manifest.supported_tool_versions,
            sha256=sha256(content).hexdigest(),
            content=content,
        )
    return None
