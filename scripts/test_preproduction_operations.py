from pathlib import Path

import preproduction_operations as operations
import pytest
from preproduction_manifest import Manifest, PreflightError
from test_preproduction import manifest_data

from harbor.config import Settings


def test_backup_demands_quiescence_before_runtime(tmp_path: Path) -> None:
    manifest = Manifest.model_validate(manifest_data(tmp_path))
    with pytest.raises(PreflightError, match="quiesced"):
        operations.backup(manifest, tmp_path / "backup.json")


def test_backup_rejects_existing_destination(tmp_path: Path) -> None:
    manifest = Manifest.model_validate(manifest_data(tmp_path))
    destination = tmp_path / "backup.json"
    destination.write_text("retain-existing")
    with pytest.raises(PreflightError, match="new destination"):
        operations.backup(manifest, destination, True)
    assert destination.read_text() == "retain-existing"


def test_backup_calls_existing_export_with_explicit_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harbor import maintenance

    manifest = Manifest.model_validate(manifest_data(tmp_path))
    captured: list[tuple[Settings, Path]] = []

    async def export(settings: Settings, destination: Path) -> None:
        captured.append((settings, destination))

    monkeypatch.setattr(operations, "validate_runtime", lambda manifest: None)
    monkeypatch.setattr(maintenance, "export_backup", export)
    destination = tmp_path / "backup.json"
    operations.backup(manifest, destination, True)
    assert len(captured) == 1
    assert captured[0][0].preproduction_release_id == manifest.preproduction_release_id
    assert captured[0][0].database_url == manifest.database_url.get_secret_value()
    assert captured[0][1] == destination


def test_restore_rejects_same_database_and_data(tmp_path: Path) -> None:
    manifest = Manifest.model_validate(manifest_data(tmp_path))
    with pytest.raises(PreflightError, match="different database"):
        operations.restore_verify(manifest, manifest, tmp_path / "backup.json")


def test_restore_calls_guarded_import_only_for_disjoint_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harbor import maintenance

    original = Manifest.model_validate(manifest_data(tmp_path))
    data = manifest_data(tmp_path)
    data["database_url"] = data["database_url"].replace(
        "casefile_preproduction", "casefile_preproduction_restore"
    )
    data["data_dir"] = data["data_dir"] + "-restore-preproduction"
    target = Manifest.model_validate(data)
    source = tmp_path / "backup.json"
    source.write_text("synthetic-boundary-fixture")
    captured: list[Settings] = []

    async def restore(settings: Settings, archive: Path) -> None:
        assert archive == source
        captured.append(settings)

    monkeypatch.setattr(operations, "validate_runtime", lambda manifest: None)
    monkeypatch.setattr(maintenance, "import_backup", restore)
    operations.restore_verify(original, target, source)
    assert len(captured) == 1
    assert captured[0].database_url == target.database_url.get_secret_value()
    assert captured[0].data_dir == target.data_dir


@pytest.mark.parametrize("command", ["worker", "init"])
def test_worker_and_init_reuse_explicit_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    from harbor import cli, worker

    manifest = Manifest.model_validate(manifest_data(tmp_path))
    captured: list[Settings] = []

    async def execute(settings: Settings, *, once: bool = False) -> None:
        captured.append(settings)

    monkeypatch.setattr(operations, "validate_runtime", lambda manifest: None)
    monkeypatch.setattr(cli, "initialize", execute)
    monkeypatch.setattr(worker, "run_worker", execute)
    if command == "worker":
        operations.worker(manifest, once=True)
    else:
        operations.initialize(manifest)
    assert len(captured) == 1
    assert captured[0].deployment_profile == "preproduction"
    assert captured[0].database_url == manifest.database_url.get_secret_value()
    assert captured[0].development_token.get_secret_value() == ""
