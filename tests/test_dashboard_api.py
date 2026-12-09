from typing import Final
from uuid import uuid4

import anyio
import httpx
import org_fixture
import pytest
from fastapi import HTTPException, Request
from object_set_seed import user_client
from test_dataset_support import workspace

from harbor import org_store
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_records import IngestionSession

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]
PATH: Final = "/api/dashboards"


async def test_dashboard_history_catalog_and_exact_retry(client: httpx.AsyncClient) -> None:
    before = await workspace(client)
    request = {"title": "Overview", "panels": [], "request_id": str(uuid4())}
    created = await client.post(PATH, json=request)
    assert created.status_code == 201, created.text
    first = created.json()
    endpoint = f"{PATH}/{first['dashboard_id']}"
    assert first["version"] == 1 and first["expected_version"] is None
    saved = await client.post(
        endpoint + "/versions",
        json={
            **request,
            "title": "Revised",
            "request_id": str(uuid4()),
            "expected_version": 1,
        },
    )
    assert saved.status_code == 201, saved.text
    assert saved.json()["version"] == 2
    assert (await client.get(endpoint)).json() == saved.json()
    assert (await client.get(endpoint + "/versions/1")).json() == first
    assert [v["version"] for v in (await client.get(endpoint + "/versions")).json()] == [2, 1]
    catalog = (await client.get(PATH)).json()[0]
    assert (catalog["title"], catalog["version"]) == ("Revised", 2)
    assert catalog["created_at"] == first["created_at"]
    assert catalog["updated_at"] == saved.json()["created_at"]
    assert (await client.post(PATH, json=request)).json() == first
    after = await workspace(client)
    assert after.meta.version == before.meta.version
    assert len(after.audit) == len(before.audit) + 2


async def test_dashboard_conflicting_retries_and_stale_save(client: httpx.AsyncClient) -> None:
    request = {"title": "Overview", "panels": [], "request_id": str(uuid4())}
    first = (await client.post(PATH, json=request)).json()
    endpoint = f"{PATH}/{first['dashboard_id']}/versions"
    assert (await client.post(PATH, json={**request, "title": "Different"})).status_code == 409
    save = {**request, "request_id": str(uuid4()), "expected_version": 1}
    saved = await client.post(endpoint, json=save)
    assert saved.status_code == 201
    assert (await client.post(endpoint, json=save)).json() == saved.json()
    assert (await client.post(endpoint, json={**save, "expected_version": 2})).status_code == 409
    assert (
        await client.post(endpoint, json={**save, "request_id": str(uuid4())})
    ).status_code == 409
    assert (
        await client.post(PATH, json={**request, "request_id": save["request_id"]})
    ).status_code == 409
    other = (await client.post(PATH, json={**request, "request_id": str(uuid4())})).json()
    assert (
        await client.post(f"{PATH}/{other['dashboard_id']}/versions", json=save)
    ).status_code == 409


async def test_dashboard_parallel_saves_have_one_winner(client: httpx.AsyncClient) -> None:
    request = {"title": "Overview", "panels": [], "request_id": str(uuid4())}
    first = (await client.post(PATH, json=request)).json()
    statuses: list[int] = []

    async def save() -> None:
        response = await client.post(
            f"{PATH}/{first['dashboard_id']}/versions",
            json={
                **request,
                "request_id": str(uuid4()),
                "expected_version": 1,
            },
        )
        statuses.append(response.status_code)

    async with anyio.create_task_group() as group:
        group.start_soon(save)
        group.start_soon(save)
    assert sorted(statuses) == [201, 409]


async def outsider(settings: Settings, staff_id: str) -> str:
    """A user whose read-only Team reads only its own source, not the root's (R5); its id."""
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            root_id = (await org_store.load_tree(session)).root_id
            team = await org_fixture.add_team(
                session, root_id, "Financial crime", "Test", "Test", "read", readers=()
            )
            await org_store.create_user(
                session, org_fixture.ACTOR, staff_id=staff_id, display_name="Vic", team_id=team.id
            )
            await org_fixture.add_member(session, "cara", "reviewer")
            return team.id
    finally:
        await database.close()


async def test_dashboards_follow_their_authors_team(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a dashboard saved by local-developer, whose Team is the root Team.
    request = {"title": "Overview", "panels": [], "request_id": str(uuid4())}
    created = await client.post(PATH, json=request)
    assert created.status_code == 201, created.text
    dashboard_id = created.json()["dashboard_id"]
    endpoint = f"{PATH}/{dashboard_id}"
    unknown = f"{PATH}/{uuid4()}"
    suffixes = ("", "/versions", "/versions/1")
    team_id = await outsider(settings, "vic")
    async with user_client(settings, "cara") as cara:
        # When cara, another member of the root Team, reads it, then all four GETs answer 200.
        listed = await cara.get(PATH)
        assert [(d["id"], d["data_source_id"]) for d in listed.json()] == [
            (dashboard_id, org_store.ROOT.id)
        ]
        for suffix in suffixes:
            assert (await cara.get(endpoint + suffix)).status_code == 200
    async with user_client(settings, "vic") as vic:
        # When vic, whose Team does not read the root source, reads it.
        listed = await vic.get(PATH)
        # Then it is absent and every route looks like an unknown id, saving included.
        assert listed.status_code == 200 and listed.json() == []
        for suffix in suffixes:
            hidden, missing = await vic.get(endpoint + suffix), await vic.get(unknown + suffix)
            assert (hidden.status_code, hidden.text) == (missing.status_code, missing.text)
            assert hidden.status_code == 404
        save = {**request, "request_id": str(uuid4()), "expected_version": 1}
        hidden = await vic.post(endpoint + "/versions", json=save)
        missing = await vic.post(unknown + "/versions", json={**save, "request_id": str(uuid4())})
        assert (hidden.status_code, hidden.text) == (missing.status_code, missing.text)
        assert hidden.status_code == 404
        # And she can create her own, which carries her Team's source.
        own = await vic.post(PATH, json={**request, "request_id": str(uuid4())})
        assert own.status_code == 201, own.text
        assert [(d["id"], d["data_source_id"]) for d in (await vic.get(PATH)).json()] == [
            (own.json()["dashboard_id"], team_id)
        ]


async def test_only_the_author_saves_a_new_dashboard_version(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a dashboard saved by local-developer and cara, a root Team member who can read it.
    request = {"title": "Overview", "panels": [], "request_id": str(uuid4())}
    created = await client.post(PATH, json=request)
    assert created.status_code == 201, created.text
    endpoint = f"{PATH}/{created.json()['dashboard_id']}"
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, "cara", "reviewer")
    finally:
        await database.close()
    save = {"title": "Taken over", "panels": [], "expected_version": 1}
    async with user_client(settings, "cara") as cara:
        assert (await cara.get(endpoint)).status_code == 200
        # When cara saves a new version of it.
        refused = await cara.post(endpoint + "/versions", json={**save, "request_id": str(uuid4())})
        # Then it is refused with the author rule and the dashboard is unchanged.
        assert (refused.status_code, refused.json()) == (
            403,
            {"detail": "Only the dashboard's author can save a new version."},
        )
        assert (await cara.get(endpoint)).json()["version"] == 1
    # And the author can still save one.
    saved = await client.post(endpoint + "/versions", json={**save, "request_id": str(uuid4())})
    assert saved.status_code == 201, saved.text


async def test_dashboard_retry_belongs_to_actor(
    client: httpx.AsyncClient, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = {"title": "Overview", "panels": [], "request_id": str(uuid4())}
    assert (await client.post(PATH, json=request)).status_code == 201
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, "other", "reviewer")
    finally:
        await database.close()

    async def other_identity(request: Request, settings: Settings) -> Identity:
        return Identity(id="other")

    monkeypatch.setattr("harbor.dataset_routes.identify", other_identity)
    assert (await client.post(PATH, json=request)).status_code == 409


async def test_dashboard_audit_failure_rolls_back_rows(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail_audit(scope: IngestionSession, operation: str, target_id: str) -> None:
        raise HTTPException(503, "Audit unavailable")

    monkeypatch.setattr("harbor.dashboard_store.record_ingestion_event", fail_audit)
    response = await client.post(
        PATH,
        json={
            "title": "Overview",
            "panels": [],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 503
    assert (await client.get(PATH)).json() == []
