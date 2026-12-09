from __future__ import annotations

from pathlib import Path
from typing import Literal, assert_never

import preproduction_operations as operations
import pytest
from preproduction_manifest import Manifest, PreflightError
from test_preproduction import manifest_data

from harbor.config import Settings


@pytest.fixture
def copied_operator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    casefile = tmp_path / "Application Support" / "Casefile"
    source = casefile / "preproduction" / "release" / "operator" / "preproduction_operations.py"
    source.parent.mkdir(parents=True)
    source.write_text("synthetic operator location")
    monkeypatch.setattr(operations, "__file__", str(source))
    return casefile


def test_copied_operator_accepts_sibling_backup_path(copied_operator: Path) -> None:
    destination = copied_operator / "preproduction-backups" / "manual.json"
    assert operations.private_file_path(destination) == destination
    assert not destination.exists()


def test_copied_backup_reaches_existing_export_without_creating_files(
    tmp_path: Path,
    copied_operator: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from harbor import maintenance

    manifest = Manifest.model_validate(manifest_data(tmp_path))
    destination = copied_operator / "preproduction-backups" / "manual.json"
    captured: list[Path] = []

    async def export(settings: Settings, target: Path) -> None:
        captured.append(target)

    monkeypatch.setattr(operations, "validate_runtime", lambda manifest: None)
    monkeypatch.setattr(maintenance, "export_backup", export)
    operations.backup(manifest, destination, quiesced=True)
    assert captured == [destination]
    assert not destination.exists()


@pytest.mark.parametrize("marker", ["directory", "file"])
def test_copied_operator_denies_checkout_destinations(
    tmp_path: Path,
    copied_operator: Path,
    marker: Literal["directory", "file"],
) -> None:
    root = tmp_path / "checkout"
    root.mkdir()
    git = root / ".git"
    match marker:
        case "directory":
            git.mkdir()
        case "file":
            git.write_text("gitdir: synthetic-worktree-metadata")
        case unreachable:
            assert_never(unreachable)
    with pytest.raises(PreflightError):
        operations.private_file_path(root / "backup.json")


def test_original_checkout_stays_denied() -> None:
    root = Path(__file__).resolve().parents[1]
    with pytest.raises(PreflightError):
        operations.private_file_path(root / "manual-backup.json")


@pytest.mark.parametrize("name", ["relative.json", ".env", "parent-traversal"])
def test_unsafe_backup_paths_stay_denied(tmp_path: Path, name: str) -> None:
    paths = {
        "relative.json": Path("relative.json"),
        ".env": tmp_path / ".env" / "backup.json",
        "parent-traversal": tmp_path / ".." / "backup.json",
    }
    with pytest.raises(PreflightError):
        operations.private_file_path(paths[name])


def test_linked_backup_parent_stays_denied(tmp_path: Path) -> None:
    link = tmp_path / "linked"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(PreflightError):
        operations.private_file_path(link / "backup.json")


def test_existing_backup_is_preserved(tmp_path: Path, copied_operator: Path) -> None:
    manifest = Manifest.model_validate(manifest_data(tmp_path))
    destination = copied_operator / "preproduction-backups" / "manual.json"
    destination.parent.mkdir()
    destination.write_text("existing synthetic backup")
    with pytest.raises(PreflightError):
        operations.backup(manifest, destination, quiesced=True)
    assert destination.read_text() == "existing synthetic backup"


@pytest.mark.parametrize("field", ["data_dir", "web_dir"])
def test_backup_cannot_target_selected_data_or_frontend(tmp_path: Path, field: str) -> None:
    manifest = Manifest.model_validate(manifest_data(tmp_path))
    destinations = {"data_dir": manifest.data_dir, "web_dir": manifest.web_dir}
    with pytest.raises(PreflightError):
        operations.backup(manifest, destinations[field] / "backup.json", quiesced=True)
