from pathlib import Path
from typing import Literal
from uuid import uuid4

import httpx
import pytest
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_import_backup import rewrite

from harbor.config import Settings
from harbor.main import create_app
from harbor.maintenance import MaintenanceError, export_backup, import_backup

pytestmark = pytest.mark.anyio
BASE = "/api/dashboards"


async def test_restored_dashboard_keeps_exact_history(
    client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    tmp_path: Path,
) -> None:
    response = await client.post(
        BASE,
        json={
            "title": "Shared investigation",
            "panels": [],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    original = response.json()
    path = BASE + "/" + original["dashboard_id"]
    response = await client.post(
        path + "/versions",
        json={
            "title": "Updated investigation",
            "panels": [],
            "expected_version": 1,
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    latest = response.json()
    source, destination = tmp_path / "source.json", tmp_path / "destination.json"
    await export_backup(settings, source)
    await import_backup(restore_settings, source)
    await export_backup(restore_settings, destination)
    before, after = read_backup(source), read_backup(destination)
    assert after.version == 21
    assert after.dashboards == before.dashboards
    assert after.dashboard_versions == before.dashboard_versions
    assert after.workspaces == before.workspaces
    app = create_app(restore_settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers=client.headers,
        ) as restored:
            assert (await restored.get(path)).json() == latest
            assert (await restored.get(path + "/versions/1")).json() == original


@pytest.mark.parametrize("tamper", ["gap", "excessive_version", "audit", "audit_actor"])
async def test_invalid_dashboard_history_is_rejected_before_restore(
    client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    tmp_path: Path,
    tamper: Literal["gap", "excessive_version", "audit", "audit_actor"],
) -> None:
    response = await client.post(
        BASE,
        json={
            "title": "History",
            "panels": [],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201
    source = tmp_path / "source.json"
    await export_backup(settings, source)
    snapshot = read_backup(source)
    match tamper:
        case "gap":
            tampered = snapshot.model_copy(update={"dashboard_versions": []})
            error = "history contains gaps"
        case "excessive_version":
            tampered = snapshot.model_copy(
                update={
                    "dashboards": [snapshot.dashboards[0].model_copy(update={"version": 10**12})],
                }
            )
            error = "history contains gaps"
        case "audit" | "audit_actor":
            workspaces = [
                workspace.model_copy(
                    update={
                        "audit": [
                            event.model_copy(update={"actor": "someone-else"})
                            if event.operation.startswith("dashboard.")
                            else event
                            for event in workspace.audit
                            if tamper == "audit_actor"
                            or not event.operation.startswith("dashboard.")
                        ],
                    }
                )
                for workspace in snapshot.workspaces
            ]
            tampered = snapshot.model_copy(update={"workspaces": workspaces})
            error = "successful audit event"
    broken = tmp_path / "broken.json"
    rewrite(broken, tampered)
    with pytest.raises(MaintenanceError, match=error):
        await import_backup(restore_settings, broken)
    assert not restore_settings.data_dir.exists()
