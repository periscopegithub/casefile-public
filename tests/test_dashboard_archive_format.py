import pytest

from harbor.maintenance import Backup


def empty_backup(version: int | None = None) -> Backup:
    if version is None:
        return Backup(workspaces=[], jobs=[], files={}, model_usage={})
    return Backup(version=version, workspaces=[], jobs=[], files={}, model_usage={})


def test_new_backup_uses_dashboard_format() -> None:
    snapshot = empty_backup()
    assert snapshot.version == 21
    assert snapshot.model_dump()["dashboards"] == []
    assert snapshot.model_dump()["dashboard_versions"] == []


@pytest.mark.parametrize("version", range(2, 13))
def test_old_backup_formats_remain_readable(version: int) -> None:
    snapshot = empty_backup(version)
    assert snapshot.version == version
    assert snapshot.model_dump()["dashboards"] == []
