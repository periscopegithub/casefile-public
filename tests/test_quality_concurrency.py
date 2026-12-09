import anyio
import httpx
import org_fixture
import pytest
from sqlalchemy import func, select
from test_dataset_support import PREFIX, create_people
from test_dataset_support import dataset_lab as dataset_lab
from test_quality_api import activation, draft
from test_quality_api import quality_client as quality_client

from harbor.config import Settings
from harbor.database import WORKSPACE_ID, Database, WorkspaceMetaRow
from harbor.quality_rows import QualityPolicyActivationRow
from harbor.store import workspace_from_row

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]


async def test_concurrent_activations_have_one_winner_and_one_audit(
    client: httpx.AsyncClient,
    quality_client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await create_people(client)
    base = f"{PREFIX}/{fixture.dataset.id}/quality-policies"
    for _ in range(2):
        assert (await quality_client.post(base, json=draft())).status_code == 201
    statuses: list[int] = []

    async def activate(version: int) -> None:
        response = await quality_client.post(
            f"{base}/{version}/activate", json=activation(), headers=org_fixture.APPROVER_HEADERS
        )
        statuses.append(response.status_code)

    async with anyio.create_task_group() as group:
        group.start_soon(activate, 1)
        group.start_soon(activate, 2)
    assert sorted(statuses) == [200, 409]
    database = Database(settings)
    try:
        async with database.sessions() as session:
            row = await session.get(WorkspaceMetaRow, WORKSPACE_ID)
            assert row is not None
            workspace = workspace_from_row(row)
            assert workspace.meta.version == 2
            assert sum(a.operation == "dataset.quality.activated" for a in workspace.audit) == 1
            count = await session.scalar(
                select(func.count()).select_from(QualityPolicyActivationRow)
            )
            assert count == 1
    finally:
        await database.close()


async def test_save_request_replay_does_not_conflate_boolean_and_number(
    client: httpx.AsyncClient,
    quality_client: httpx.AsyncClient,
) -> None:
    fixture = await create_people(client)
    base = f"{PREFIX}/{fixture.dataset.id}/quality-policies"
    payload = draft()
    payload["checks"] = [
        {
            "kind": "allowed_values",
            "id": "a",
            "name": "Allowed",
            "severity": "blocking",
            "property_name": "value",
            "values": [1],
        }
    ]
    assert (await quality_client.post(base, json=payload)).status_code == 201
    payload["checks"][0]["values"] = [True]
    assert (await quality_client.post(base, json=payload)).status_code == 409


async def test_concurrent_same_activation_request_is_idempotent(
    client: httpx.AsyncClient,
    quality_client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await create_people(client)
    base = f"{PREFIX}/{fixture.dataset.id}/quality-policies"
    assert (await quality_client.post(base, json=draft())).status_code == 201
    request = activation()
    statuses: list[int] = []

    async def activate() -> None:
        response = await quality_client.post(
            f"{base}/1/activate", json=request, headers=org_fixture.APPROVER_HEADERS
        )
        statuses.append(response.status_code)

    async with anyio.create_task_group() as group:
        group.start_soon(activate)
        group.start_soon(activate)
    assert statuses == [200, 200]
    database = Database(settings)
    try:
        async with database.sessions() as session:
            row = await session.get(WorkspaceMetaRow, WORKSPACE_ID)
            assert row is not None
            assert workspace_from_row(row).meta.version == 2
            count = await session.scalar(
                select(func.count()).select_from(QualityPolicyActivationRow)
            )
            assert count == 1
    finally:
        await database.close()
