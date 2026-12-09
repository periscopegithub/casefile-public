import pytest

from harbor.maintenance import Backup


def test_current_backup_format_is_eleven() -> None:
    snapshot = Backup(workspaces=[], jobs=[], files={}, model_usage={})
    assert snapshot.version == 21
    assert snapshot.quality_policies == []
    assert snapshot.quality_policy_states == []
    assert snapshot.quality_policy_activations == []


@pytest.mark.parametrize("version", range(2, 11))
def test_legacy_backup_without_quality_preserves_version(version: int) -> None:
    snapshot = Backup.model_validate(
        {
            "version": version,
            "workspaces": [],
            "jobs": [],
            "files": {},
            "model_usage": {},
        }
    )
    assert snapshot.version == version
    assert snapshot.quality_policies == []
