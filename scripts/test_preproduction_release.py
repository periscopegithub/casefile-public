import json
from hashlib import sha256
from pathlib import Path

import pytest
from preproduction_manifest import Manifest, PreflightError
from preproduction_release import Inventory, verify_inventory, verify_release
from test_preproduction import manifest_data

import harbor


def inventory(root: Path) -> dict:
    files = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        content = path.read_bytes()
        files.append(
            {
                "path": path.relative_to(root).as_posix(),
                "bytes": len(content),
                "sha256": sha256(content).hexdigest(),
            }
        )
    digest = sha256(json.dumps(files, separators=(",", ":")).encode()).hexdigest()
    return {"exists": True, "files": files, "sha256": digest}


def release_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Manifest:
    data = manifest_data(tmp_path)
    backend = tmp_path / "backend"
    for name in (
        "src/harbor/__init__.py",
        "pyproject.toml",
        "uv.lock",
        "web/package.json",
        "web/pnpm-lock.yaml",
    ):
        path = backend / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("synthetic release fixture\n")
    monkeypatch.setattr(harbor, "__file__", str(backend / "src/harbor/__init__.py"))
    artifact = Path(data["web_dir"])
    artifact.mkdir()
    (artifact / "index.html").write_text("<html>synthetic</html>")
    config = {
        "schemaVersion": 1,
        "sourceRevision": "a" * 40,
        "publicOrigin": data["preproduction_origin"],
        "upstreamOrigin": "https://origin.test.invalid",
        "supabaseUrl": data["supabase_url"],
        "supabasePublishableKey": data["supabase_publishable_key"],
    }
    backend_inventory = inventory(backend)
    binding = {
        "source": "b" * 64,
        "backend": backend_inventory["sha256"],
        "configuration": sha256(json.dumps(config, separators=(",", ":")).encode()).hexdigest(),
        "tools": "c" * 64,
    }
    identity = sha256(json.dumps(binding, separators=(",", ":")).encode()).hexdigest()
    tested = {
        "schemaVersion": 1,
        "status": "verified-preproduction",
        "releaseId": identity,
        "config": config,
        "artifactRoot": str(artifact),
        "artifact": inventory(artifact),
        "backend": {"snapshotDir": str(backend), "inventory": backend_inventory},
        "source": {"sha256": binding["source"]},
        "tools": {"sha256": binding["tools"]},
        "checks": ["typecheck", "frontend-tests", "artifact-http"],
    }
    Path(data["tested_artifact_manifest"]).write_text(json.dumps(tested))
    data["preproduction_release_id"] = identity
    return Manifest.model_validate(data)


def test_verifies_matching_installed_backend_and_frontend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = release_fixture(tmp_path, monkeypatch)
    verify_release(manifest)


OS_METADATA = (".DS_Store", "._module.py", "Thumbs.db", "desktop.ini")


def test_installed_backend_ignores_os_metadata_added_after_testing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest = release_fixture(tmp_path, monkeypatch)
    for folder in (tmp_path / "backend/src", tmp_path / "backend/src/harbor"):
        for name in OS_METADATA:
            (folder / name).write_text("finder")
    verify_release(manifest)


def test_older_inventory_that_lists_os_metadata_still_verifies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "backend/src/harbor").mkdir(parents=True)
    (tmp_path / "backend/src/.DS_Store").write_text("finder")
    manifest = release_fixture(tmp_path, monkeypatch)
    verify_release(manifest)
    (tmp_path / "backend/src/.DS_Store").write_text("changed")
    with pytest.raises(PreflightError):
        verify_release(manifest)


@pytest.mark.parametrize("change", ["backend", "frontend", "extra-backend", "release-id"])
def test_rejects_release_drift(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    manifest = release_fixture(tmp_path, monkeypatch)
    paths = {
        "backend": tmp_path / "backend/src/harbor/__init__.py",
        "frontend": manifest.web_dir / "index.html",
        "extra-backend": tmp_path / "backend/src/harbor/unreviewed.py",
    }
    if change in paths:
        paths[change].write_text("changed")
    else:
        manifest = manifest.model_copy(update={"preproduction_release_id": "d" * 64})
    with pytest.raises(PreflightError):
        verify_release(manifest)


def test_inventory_rejects_traversal_before_reading(tmp_path: Path) -> None:
    payload = {
        "exists": True,
        "sha256": "a" * 64,
        "files": [{"path": "../private", "bytes": 0, "sha256": "a" * 64}],
    }
    with pytest.raises(PreflightError, match="Unsafe"):
        verify_inventory(tmp_path, Inventory.model_validate(payload))
