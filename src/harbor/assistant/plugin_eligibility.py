"""Process-local eligibility cache; callers run filesystem work in a worker thread."""

from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from pydantic import ValidationError

from harbor.assistant.card_inventory import CardRelease
from harbor.config import Settings
from harbor.inference import InferenceUnavailable


class PluginEligibilityUnavailable(InferenceUnavailable):
    def __init__(self) -> None:
        super().__init__(
            "Assistant plugin eligibility is unavailable; dispatch refused. "
            "Check the tested release inventory; no automatic retry."
        )


def stamp(path: Path) -> tuple[Path, int, int]:
    if any(part.is_symlink() for part in (path, *path.parents)):
        raise PluginEligibilityUnavailable()
    metadata = path.stat()
    return path, metadata.st_mtime_ns, metadata.st_size


@lru_cache(maxsize=16)
def _eligible(
    release_id: str,
    manifest_stamp: tuple[Path, int, int],
    sources: tuple[tuple[Path, int, int], ...],
) -> frozenset[Path]:
    manifest, _, size = manifest_stamp
    if size > 2_000_000:
        raise PluginEligibilityUnavailable()
    release = CardRelease.model_validate_json(manifest.read_bytes())
    if release.releaseId != release_id:
        raise PluginEligibilityUnavailable()
    root = Path(__file__).resolve().parents[3]
    inventory = {item.path: item for item in release.backend.inventory.files}
    eligible: set[Path] = set()
    for source_stamp in sources:
        path, _, _ = source_stamp
        if not path.is_relative_to(root):
            continue
        expected = inventory.get(path.relative_to(root).as_posix())
        if expected is None:
            continue
        content = path.read_bytes()
        if stamp(path) != source_stamp:
            raise PluginEligibilityUnavailable()
        if len(content) == expected.bytes and sha256(content).hexdigest() == expected.sha256:
            eligible.add(path)
    if stamp(manifest) != manifest_stamp:
        raise PluginEligibilityUnavailable()
    return frozenset(eligible)


def eligible_sources(settings: Settings, sources: tuple[Path, ...]) -> frozenset[Path]:
    manifest = settings.assistant_card_release_manifest
    if manifest is None or not manifest.is_absolute() or manifest.name.startswith(".env"):
        raise PluginEligibilityUnavailable()
    try:
        manifest_stamp = stamp(manifest)
        # Cached parsing must not bypass a newly unreadable release manifest.
        with manifest.open("rb"):
            pass
        return _eligible(
            settings.preproduction_release_id,
            manifest_stamp,
            tuple(stamp(path) for path in sources),
        )
    except (OSError, ValueError, ValidationError):
        raise PluginEligibilityUnavailable() from None
