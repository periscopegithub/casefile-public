from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import preproduction_control_contract as contract
import pytest
from preproduction_manifest import PreflightError
from test_preproduction_control import config_path as config_path


@pytest.fixture
def runtime_dir() -> Iterator[Path]:
    with TemporaryDirectory(prefix="r", dir="/private/tmp") as directory:
        yield Path(directory)


@pytest.fixture
def relocated_config(config_path: Path, runtime_dir: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = runtime_dir / "Application Support" / "Casefile" / "preproduction"
    operator_dir = root / "release" / "operator"
    operator_dir.mkdir(parents=True, mode=0o700)
    source = operator_dir / "preproduction_control_contract.py"
    source.write_text("fixture")
    source.chmod(0o600)
    operator = operator_dir / "preproduction.py"
    operator.write_text("fixture")
    operator.chmod(0o600)
    runtime = root / "runtime"
    runtime.mkdir(mode=0o700)
    selected = contract.ControllerConfig.model_validate_json(config_path.read_bytes())
    for manifest in (selected.backend_manifest, selected.console_manifest):
        data = json.loads(manifest.read_text())
        data["tested_artifact_manifest"] = str(operator_dir.parent / "tested.json")
        manifest.write_text(json.dumps(data))
    private = root / "config"
    private.mkdir(mode=0o700)
    relocated = private / "controller.json"
    relocated.write_text(
        selected.model_copy(
            update={"runtime_dir": runtime, "operator_script": operator}
        ).model_dump_json()
    )
    relocated.chmod(0o600)
    monkeypatch.setattr(contract, "__file__", str(source))
    return relocated


def test_relocated_sibling_runtime_with_spaces_accepted(relocated_config: Path) -> None:
    selected = contract.load_config(relocated_config)
    assert "Application Support" in selected.runtime_dir.parts
    assert selected.runtime_dir.name == "runtime"


@pytest.mark.parametrize("marker", ["directory", "file"])
@pytest.mark.parametrize("location", ["source", "runtime"])
def test_actual_checkout_runtime_refused(
    relocated_config: Path, marker: str, location: str
) -> None:
    selected = contract.ControllerConfig.model_validate_json(relocated_config.read_bytes())
    root = selected.operator_script.parents[2] if location == "source" else selected.runtime_dir
    git = root / ".git"
    if marker == "directory":
        git.mkdir()
    else:
        git.write_text("gitdir: fixture")
    with pytest.raises(PreflightError, match="Runtime must be disjoint"):
        contract.load_config(relocated_config)


@pytest.mark.parametrize("location", ["config", "operator", "release"])
def test_relocated_protected_directory_overlap_refused(
    relocated_config: Path, location: str
) -> None:
    selected = contract.ControllerConfig.model_validate_json(relocated_config.read_bytes())
    if location == "config":
        runtime = relocated_config.parent
    elif location == "operator":
        runtime = selected.operator_script.parent
    else:
        from preproduction_manifest import load_manifest

        release = load_manifest(selected.backend_manifest).tested_artifact_manifest.parent
        runtime = release / "runtime"
        runtime.mkdir(mode=0o700)
    relocated_config.write_text(
        selected.model_copy(update={"runtime_dir": runtime}).model_dump_json()
    )
    with pytest.raises(PreflightError, match="Runtime must be disjoint") as error:
        contract.load_config(relocated_config)
    assert "token-sentinel" not in str(error.value)
    assert str(runtime) not in str(error.value)
