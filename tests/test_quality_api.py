from collections.abc import AsyncIterator
from typing import TypedDict
from uuid import uuid4

import httpx
import org_fixture
import pytest
from fastapi import FastAPI
from pydantic import JsonValue
from sqlalchemy import func, select
from test_dataset_support import PREFIX, create_people, role
from test_dataset_support import dataset_lab as dataset_lab

from harbor.config import Settings
from harbor.database import WORKSPACE_ID, Database, WorkspaceMetaRow
from harbor.dataset_routes import ingestion_scope
from harbor.org_rules import HIGHER_TEAM_ONLY, NO_TEAM, SAME_PERSON
from harbor.quality_contracts import QualityPolicyVersion
from harbor.quality_rows import QualityPolicyActivationRow
from harbor.store import workspace_from_row

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
APPROVER = org_fixture.APPROVER_HEADERS


@pytest.fixture
async def quality_client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    from harbor.quality_routes import quality_router

    database = Database(settings)
    app = FastAPI()
    app.include_router(quality_router(ingestion_scope(database, settings)), prefix=PREFIX)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={"Authorization": f"Bearer {settings.development_token.get_secret_value()}"},
        ) as client:
            yield client
    finally:
        await database.close()


class DraftPayload(TypedDict):
    name: str
    request_id: str
    checks: list[dict[str, JsonValue]]


class ActivationPayload(TypedDict):
    request_id: str
    expected_version: int
    expected_active_version: int | None
    acknowledged: bool


def draft() -> DraftPayload:
    return {
        "name": "Quality",
        "request_id": str(uuid4()),
        "checks": [
            {
                "kind": "required",
                "id": "country",
                "name": "Country",
                "severity": "blocking",
                "property_name": "country",
            }
        ],
    }


def activation(version: int = 1, active_version: int | None = None) -> ActivationPayload:
    return {
        "request_id": str(uuid4()),
        "expected_version": version,
        "expected_active_version": active_version,
        "acknowledged": True,
    }


async def test_editor_saves_immutable_scoped_versions_with_exact_replay(
    client: httpx.AsyncClient,
    quality_client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await create_people(client)
    base = f"{PREFIX}/{fixture.dataset.id}/quality-policies"
    await role(settings, "investigator")
    payload = draft()
    first = await quality_client.post(base, json=payload)
    assert first.status_code == 201, first.text
    value = QualityPolicyVersion.model_validate(first.json())
    assert value.version == 1 and value.dataset_id == fixture.dataset.id
    assert (await quality_client.post(base, json=payload)).json() == first.json()
    assert (await quality_client.post(base, json=dict(payload, name="Changed"))).status_code == 409
    second = await quality_client.post(base, json=draft())
    assert second.json()["version"] == 2
    assert (await quality_client.get(f"{base}/1")).json() == first.json()
    assert [v["version"] for v in (await quality_client.get(base)).json()] == [2, 1]
    assert (await quality_client.get(f"{PREFIX}/{fixture.dataset.id}/quality-policy")).json() == {
        "active_version": None
    }


async def test_activation_is_reviewer_cas_audited_and_idempotent(
    client: httpx.AsyncClient,
    quality_client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    from harbor.quality_store import get_active_policy, get_quality_policy

    fixture = await create_people(client)
    base = f"{PREFIX}/{fixture.dataset.id}/quality-policies"
    await quality_client.post(base, json=draft())
    request = activation()
    first = await quality_client.post(f"{base}/1/activate", json=request, headers=APPROVER)
    assert first.status_code == 200, first.text
    assert first.json() == {"active_version": 1}
    assert (
        await quality_client.post(f"{base}/1/activate", json=request, headers=APPROVER)
    ).json() == first.json()
    database = Database(settings)
    try:
        async with database.sessions() as session:
            row = await session.get(WorkspaceMetaRow, WORKSPACE_ID)
            assert row is not None
            workspace = workspace_from_row(row)
            assert workspace.meta.version == 2
            assert sum(a.operation == "dataset.quality.activated" for a in workspace.audit) == 1
            assert (
                await session.scalar(select(func.count()).select_from(QualityPolicyActivationRow))
                == 1
            )
            active = await get_active_policy(session, fixture.dataset)
            assert active == await get_quality_policy(session, fixture.dataset, 1)
    finally:
        await database.close()
    await quality_client.post(base, json=draft())
    assert (
        await quality_client.post(f"{base}/2/activate", json=activation(), headers=APPROVER)
    ).status_code == 409
    assert (
        await quality_client.post(f"{base}/2/activate", json=activation(2), headers=APPROVER)
    ).status_code == 409
    assert (
        await quality_client.post(f"{base}/2/activate", json=request, headers=APPROVER)
    ).status_code == 409
    assert (
        await quality_client.post(f"{base}/2/activate", json=activation(2, 1), headers=APPROVER)
    ).status_code == 200
    assert (
        await quality_client.post(f"{base}/1/activate", json=request, headers=APPROVER)
    ).json() == first.json()
    assert (await quality_client.get(f"{PREFIX}/{fixture.dataset.id}/quality-policy")).json() == {
        "active_version": 2
    }


async def test_policy_routes_need_a_team_and_activation_an_eligible_approver(
    client: httpx.AsyncClient,
    quality_client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    # Given a policy version drafted by local-developer.
    fixture = await create_people(client)
    base = f"{PREFIX}/{fixture.dataset.id}/quality-policies"
    await quality_client.post(base, json=draft())
    # When its author, then a second person in a read-only Team, activate it.
    own = await quality_client.post(f"{base}/1/activate", json=activation())
    await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
    read_only = await quality_client.post(f"{base}/1/activate", json=activation(), headers=APPROVER)
    # Then both are refused with the D9 reason.
    assert (own.status_code, own.json()) == (403, {"detail": SAME_PERSON})
    assert (read_only.status_code, read_only.json()) == (403, {"detail": HIGHER_TEAM_ONLY})
    # And a member without a Team can neither read, draft nor activate.
    await role(settings, "viewer")
    refused = [
        *[await quality_client.get(path) for path in (base, f"{base}/1")],
        await quality_client.get(f"{PREFIX}/{fixture.dataset.id}/quality-policy"),
        await quality_client.post(base, json=draft()),
        await quality_client.post(f"{base}/1/activate", json=activation()),
    ]
    assert [(r.status_code, r.json()) for r in refused] == [(403, {"detail": NO_TEAM})] * 5


async def test_policy_versions_cannot_cross_datasets(
    client: httpx.AsyncClient,
    quality_client: httpx.AsyncClient,
) -> None:
    first, second = await create_people(client), await create_people(client)
    first_base = f"{PREFIX}/{first.dataset.id}/quality-policies"
    second_base = f"{PREFIX}/{second.dataset.id}/quality-policies"
    await quality_client.post(first_base, json=draft())
    assert (await quality_client.get(f"{second_base}/1")).status_code == 404
    assert (
        await quality_client.post(f"{second_base}/1/activate", json=activation())
    ).status_code == 404


async def test_activation_eligibility_matches_the_activation_route(
    client: httpx.AsyncClient,
    quality_client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    # Given a policy version drafted by local-developer.
    fixture = await create_people(client)
    base = f"{PREFIX}/{fixture.dataset.id}/quality-policies"
    assert (await quality_client.post(base, json=draft())).status_code == 201
    path = f"{base}/1/approval"
    # When its author asks who may activate it.
    own = await quality_client.get(path)
    # Then the answer is the activation route's D9 reason.
    assert (own.status_code, own.json()) == (200, {"can_approve": False, "reason": SAME_PERSON})
    # When the helper approver sits in a read-only Team.
    await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
    read_only = await quality_client.get(path, headers=APPROVER)
    # Then only a higher Team may activate it.
    assert (read_only.status_code, read_only.json()) == (
        200,
        {"can_approve": False, "reason": HIGHER_TEAM_ONLY},
    )
    # When the helper approver is a global approver again.
    await org_fixture.member(settings, org_fixture.APPROVER, "approver")
    eligible = await quality_client.get(path, headers=APPROVER)
    # Then it may activate it, and the activation route agrees.
    assert (eligible.status_code, eligible.json()) == (200, {"can_approve": True, "reason": None})
    activated = await quality_client.post(f"{base}/1/activate", json=activation(), headers=APPROVER)
    assert activated.status_code == 200, activated.text
    # And an unknown version is not found.
    missing = await quality_client.get(f"{base}/99/approval")
    assert (missing.status_code, missing.json()) == (
        404,
        {"detail": "Quality policy version not found"},
    )
    # And a member without a Team is refused.
    await role(settings, "viewer")
    refused = await quality_client.get(path)
    assert (refused.status_code, refused.json()) == (403, {"detail": NO_TEAM})
