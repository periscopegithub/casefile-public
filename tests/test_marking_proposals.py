from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from marking_seed import CANARY, CANARY_SOURCE, CANARY_TEXT, INVESTIGATOR, Canary, plant_canary
from object_set_seed import user_client
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_rows import LinkRow

pytestmark = pytest.mark.anyio
API = "/api"
B = "reviewer-b"


async def add_uncleared_reviewer(session: AsyncSession, staff_id: str, hidden: str) -> None:
    team = await org_fixture.add_team(
        session, org_store.ROOT.id, "Second review", "Test", "Test", "read_approve"
    )
    every = {source.id for source in await org_store.list_sources(session)}
    for source_id in sorted(every - {team.id, hidden}):
        await org_fixture.grant_source(session, team.id, source_id)
    await org_store.create_user(
        session, org_fixture.ACTOR, staff_id=staff_id, display_name=staff_id, team_id=team.id
    )


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    planted = await plant_canary(client, settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await add_uncleared_reviewer(session, B, CANARY_SOURCE)
    finally:
        await database.close()
    return planted


@pytest.fixture
async def reviewer_b(settings: Settings, canary: Canary) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, B) as other:
        yield other


@pytest.fixture
async def investigator(settings: Settings, canary: Canary) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, INVESTIGATOR) as other:
        yield other


async def propose(client: httpx.AsyncClient, **body: Any) -> httpx.Response:
    version = (await client.get(f"{API}/workspace")).json()["meta"]["version"]
    return await client.post(
        f"{API}/proposals",
        json={"expected_version": version, "idempotency_key": str(uuid4()), **body},
    )


async def test_a_proposal_citing_marked_evidence_is_invisible_to_the_uncleared(
    client: httpx.AsyncClient,
    reviewer_b: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    approver: dict[str, str],
) -> None:
    created = await propose(
        client, title="Follow the canary", action="create_task", evidence_ids=[CANARY]
    )
    assert created.status_code == 200, created.text
    proposal = created.json()["id"]
    for viewer in (reviewer_b, investigator):
        workspace = (await viewer.get(f"{API}/workspace")).json()
        assert proposal not in {p["id"] for p in workspace["proposals"]}
        assert proposal not in {e["target_id"] for e in workspace["audit"]}
        log = (await viewer.get(f"{API}/action-types/create_task/log")).json()
        assert proposal not in {p["id"] for p in log}
    hidden = await reviewer_b.post(
        f"{API}/proposals/{proposal}/review", json={"decision": "approved"}
    )
    unknown = await reviewer_b.post(
        f"{API}/proposals/{uuid4()}/review", json={"decision": "approved"}
    )
    assert (hidden.status_code, hidden.text) == (unknown.status_code, unknown.text)
    assert hidden.status_code == 404
    log = (await client.get(f"{API}/action-types/create_task/log")).json()
    assert proposal in {p["id"] for p in log}
    approved = await client.post(
        f"{API}/proposals/{proposal}/review", json={"decision": "approved"}, headers=approver
    )
    assert approved.json()["status"] == "approved"


async def test_hidden_object_parameters_are_refused_like_missing_ones(
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    canary: Canary,
    settings: Settings,
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            link = await session.get(LinkRow, canary.link_id)
            assert link is not None
            link_type = link.payload["type_id"]
    finally:
        await database.close()
    evidence = (await investigator.get(f"{API}/workspace")).json()["evidence"][0]
    body: dict[str, Any] = {
        "title": "Probe the canary",
        "action": "create_link",
        "evidence_ids": [evidence["id"]],
        "quote": evidence["content"][:20],
    }

    def parameters(source: str) -> dict[str, str]:
        return {"link_type": link_type, "source": source, "target": canary.host_object_id}

    hidden = await propose(investigator, **body, parameters=parameters(canary.object_id))
    missing = await propose(investigator, **body, parameters=parameters("OBJ-NOPE"))
    assert hidden.status_code == 422
    assert hidden.text == missing.text
    quoted = await propose(
        investigator,
        title="Quote the canary",
        action="create_task",
        evidence_ids=[CANARY],
        quote=CANARY_TEXT,
    )
    outside = await propose(
        investigator,
        title="Quote the canary",
        action="create_task",
        evidence_ids=["E-NOPE"],
        quote=CANARY_TEXT,
    )
    assert (quoted.status_code, quoted.text) == (outside.status_code, outside.text)
