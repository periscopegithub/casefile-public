from __future__ import annotations

from pathlib import Path
from typing import Literal, assert_never

import preproduction_manifest as module
import pytest
from pydantic import ValidationError
from test_preproduction import manifest_data


@pytest.fixture
def copied_operator(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    deployment = tmp_path / "Application Support" / "Casefile" / "preproduction"
    source = deployment / "release" / "operator" / "preproduction_manifest.py"
    source.parent.mkdir(parents=True)
    source.write_text("synthetic operator location")
    monkeypatch.setattr(module, "__file__", str(source))
    return deployment


def test_relocated_operator_accepts_sibling_frontend(copied_operator: Path) -> None:
    # Given a copied operator beside its selected frontend.
    web = copied_operator / "release" / "frontend"
    # When validating the frontend, then relocation does not invent a checkout.
    assert module.Manifest.frontend_path(web) == web


def test_relocated_operator_accepts_sibling_persistent_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given the approved deployment layout without reading or modifying it.
    root = Path.home() / "Library" / "Application Support" / "Casefile" / "preproduction"
    monkeypatch.setattr(
        module, "__file__", str(root / "release/operator/preproduction_manifest.py")
    )
    # When validating persistent data, then the Casefile parent is not a checkout.
    assert module.stable_data_path(root / "data-preproduction") == root / "data-preproduction"


@pytest.mark.parametrize("field", ["data_dir", "web_dir"])
def test_original_checkout_paths_stay_denied(tmp_path: Path, field: str) -> None:
    root = Path(__file__).resolve().parents[1]
    data = manifest_data(tmp_path)
    data[field] = str(root / "nested-preproduction")
    with pytest.raises(ValidationError):
        module.Manifest.model_validate(data)


@pytest.mark.parametrize(
    "overlap", ["data-web", "data-release-ancestor", "web-operator", "data-release"]
)
def test_relocated_paths_must_be_disjoint(
    tmp_path: Path,
    copied_operator: Path,
    overlap: Literal["data-web", "data-release-ancestor", "web-operator", "data-release"],
) -> None:
    data = manifest_data(tmp_path)
    source = Path(module.__file__).parent
    release = Path(data["data_dir"]).parent / "isolated-release"
    data["tested_artifact_manifest"] = str(release / "tested.json")
    match overlap:
        case "data-web":
            data["web_dir"] = str(Path(data["data_dir"]) / "frontend")
        case "data-release-ancestor":
            root = Path.home() / "preproduction-operator"
            data["data_dir"] = str(root)
            data["web_dir"] = str(tmp_path / "frontend")
            data["tested_artifact_manifest"] = str(root / "release/tested.json")
        case "web-operator":
            data["web_dir"] = str(source / "frontend")
        case "data-release":
            data["data_dir"] = str(release / "nested-preproduction")
        case unreachable:
            assert_never(unreachable)
    with pytest.raises(ValidationError):
        module.Manifest.model_validate(data)


def test_copied_operator_symlink_refused(
    tmp_path: Path,
    copied_operator: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = Path(module.__file__)
    link = tmp_path / "linked-operator"
    link.symlink_to(source.parent, target_is_directory=True)
    monkeypatch.setattr(module, "__file__", str(link / source.name))
    data = manifest_data(tmp_path)
    data["web_dir"] = str(copied_operator / "frontend")
    with pytest.raises(ValidationError):
        module.Manifest.model_validate(data)


def test_validation_errors_can_be_sanitized(tmp_path: Path) -> None:
    data = manifest_data(tmp_path)
    data["web_dir"] = str(Path(data["data_dir"]) / "frontend")
    with pytest.raises(ValidationError) as error:
        module.Manifest.model_validate(data)
    sanitized = error.value.errors(include_input=False, include_context=False, include_url=False)
    assert all("input" not in item and "ctx" not in item for item in sanitized)
    assert data["database_url"] not in str(error.value)
    assert data["preproduction_origin_secret"] not in str(error.value)


@pytest.mark.parametrize("field", ["data_dir", "web_dir"])
def test_copied_operator_still_denies_actual_checkout(
    tmp_path: Path,
    copied_operator: Path,
    field: str,
) -> None:
    data = manifest_data(tmp_path)
    data[field] = str(Path(__file__).resolve().parents[1] / "nested-preproduction")
    with pytest.raises(ValidationError):
        module.Manifest.model_validate(data)


def test_full_manifest_accepts_secure_copied_operator(
    tmp_path: Path, copied_operator: Path
) -> None:
    data = manifest_data(tmp_path)
    data["web_dir"] = str(copied_operator / "release/frontend")
    data["tested_artifact_manifest"] = str(copied_operator / "release/tested.json")
    parsed = module.Manifest.model_validate(data)
    assert parsed.web_dir == copied_operator / "release/frontend"


@pytest.mark.parametrize(
    "permissions", [(False, 0o666), (True, 0o666), (False, 0o1666), (True, 0o1666)]
)
def test_writable_copied_operator_refused(
    tmp_path: Path,
    copied_operator: Path,
    permissions: tuple[bool, int],
) -> None:
    marker, mode = permissions
    source = copied_operator / "release/operator/preproduction_manifest.py"
    if marker:
        (source.parent / ".git").mkdir()
    original_mode = source.stat().st_mode & 0o777
    source.chmod(mode)
    data = manifest_data(tmp_path)
    data["web_dir"] = str(copied_operator / "frontend")
    try:
        with pytest.raises(ValidationError):
            module.Manifest.model_validate(data)
    finally:
        source.chmod(original_mode)
