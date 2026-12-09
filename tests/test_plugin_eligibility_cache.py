import inspect
import json
import threading
from hashlib import sha256
from pathlib import Path

import pytest

from harbor.assistant.composition import effective_assistant
from harbor.assistant.runtime import CATALOG, assistant_for
from harbor.config import Settings
from harbor.database import Database
from harbor.inference import InferenceUnavailable

pytestmark = pytest.mark.anyio


def release_settings(settings: Settings, directory: Path) -> Settings:
    baseline = assistant_for(settings)
    root = Path(__file__).resolve().parents[1]
    files = []
    for row in baseline.profile.rows:
        plugin = CATALOG.resolve(row.plugin, row.origin)
        if plugin.role not in {"tool", "context"} or plugin.mandatory:
            continue
        source = inspect.getsourcefile(plugin.apply)
        assert source is not None
        path = Path(source)
        content = path.read_bytes()
        files.append(
            {
                "path": path.relative_to(root).as_posix(),
                "bytes": len(content),
                "sha256": sha256(content).hexdigest(),
            }
        )
    manifest = directory / "release.json"
    manifest.write_text(
        json.dumps({"releaseId": "cache-fixture", "backend": {"inventory": {"files": files}}})
    )
    return settings.model_copy(
        update={
            "deployment_profile": "preproduction",
            "assistant_card_release_manifest": manifest,
            "preproduction_release_id": "cache-fixture",
        }
    )


async def test_repeated_composition_caches_release_eligibility_off_the_event_loop(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given an inventoried profile and a filesystem read observer.
    config = release_settings(settings, tmp_path)
    reads: list[int] = []
    original = Path.read_bytes
    event_thread = threading.get_ident()

    def read_bytes(path: Path) -> bytes:
        if path == config.assistant_card_release_manifest:
            reads.append(threading.get_ident())
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    database = Database(settings)
    try:
        # When two turns resolve their current composition.
        async with database.sessions() as session:
            first = await effective_assistant(session, config)
            second = await effective_assistant(session, config)
        # Then eligibility is loaded once, outside the event loop, without behavior drift.
        assert first.fingerprint == second.fingerprint
        assert len(reads) == 1
        assert reads[0] != event_thread
    finally:
        await database.close()


async def test_unreadable_release_refuses_composition_instead_of_dropping_switches(
    settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given an unreadable inventory at the filesystem boundary.
    config = release_settings(settings, tmp_path)
    original = Path.read_bytes

    def read_bytes(path: Path) -> bytes:
        if path == config.assistant_card_release_manifest:
            raise OSError("synthetic private filesystem detail")
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    database = Database(settings)
    try:
        # When a dispatch resolves its composition, then it is explicitly refused.
        async with database.sessions() as session:
            with pytest.raises(InferenceUnavailable, match="plugin eligibility.*unavailable"):
                await effective_assistant(session, config)
    finally:
        await database.close()


async def test_warm_cache_refuses_a_manifest_that_loses_read_permission(
    settings: Settings, tmp_path: Path
) -> None:
    config = release_settings(settings, tmp_path)
    manifest = config.assistant_card_release_manifest
    assert manifest is not None
    before = manifest.stat()
    database = Database(settings)
    try:
        async with database.sessions() as session:
            await effective_assistant(session, config)
            manifest.chmod(0)
            after = manifest.stat()
            assert (after.st_mtime_ns, after.st_size) == (before.st_mtime_ns, before.st_size)
            with pytest.raises(InferenceUnavailable, match="plugin eligibility.*unavailable"):
                await effective_assistant(session, config)
    finally:
        manifest.chmod(before.st_mode)
        await database.close()
