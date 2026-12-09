from collections.abc import AsyncIterator

import httpx
import pytest
from marking_seed import CANARY, INVESTIGATOR, Canary, plant_canary
from object_set_seed import user_client

from harbor.config import Settings
from harbor.database import Database
from harbor.run_records import workspace_with_runs
from harbor.schemas import Hypothesis
from harbor.store import load_workspace, save_workspace
from harbor.viewer_contracts import ViewerWorkspace

pytestmark = pytest.mark.anyio
API = "/api"


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    """Adds a hypothesis that cites the canary beside an unmarked source."""
    planted = await plant_canary(client, settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            workspace = await load_workspace(session, locked=True, ontology=False)
            visible = workspace.evidence[0].id
            hypothesis = Hypothesis(
                id="CANARY-HYPOTHESIS",
                title="Meeting",
                statement="A meeting happened.",
                supporting=[visible, CANARY],
                contradicting=[CANARY],
            )
            await save_workspace(
                session,
                workspace.model_copy(update={"hypotheses": [*workspace.hypotheses, hypothesis]}),
            )
    finally:
        await database.close()
    return planted


@pytest.fixture
async def investigator(settings: Settings, canary: Canary) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, INVESTIGATOR) as other:
        yield other


async def test_the_investigator_workspace_has_no_marked_records(
    client: httpx.AsyncClient, investigator: httpx.AsyncClient, canary: Canary
) -> None:
    held = (await client.get(f"{API}/workspace")).json()
    response = await investigator.get(f"{API}/workspace")
    assert response.status_code == 200
    assert "CANARY" not in response.text.replace("CANARY-HYPOTHESIS", "")
    assert "secret" not in response.text
    seen = response.json()
    assert len(seen["evidence"]) == len(held["evidence"]) - 1
    assert all(not e["operation"].startswith("marking.") for e in seen["audit"])
    hypothesis = next(h for h in seen["hypotheses"] if h["id"] == "CANARY-HYPOTHESIS")
    stored = next(h for h in held["hypotheses"] if h["id"] == "CANARY-HYPOTHESIS")
    assert hypothesis["supporting"] == [i for i in stored["supporting"] if i != CANARY]
    assert hypothesis["contradicting"] == []
    assert not {"restricted_supporting", "restricted_contradicting"} & hypothesis.keys()
    assert canary.object_id not in {o["id"] for o in seen["ontology"]["objects"]}
    assert canary.link_id not in {link["id"] for link in seen["ontology"]["links"]}


async def test_the_holder_workspace_is_unchanged_and_the_brief_follows_the_viewer(
    client: httpx.AsyncClient, investigator: httpx.AsyncClient, settings: Settings
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            unfiltered = (await workspace_with_runs(session)).model_dump(mode="json")
    finally:
        await database.close()
    assert (await client.get(f"{API}/workspace")).json() == unfiltered
    assert CANARY in (await client.get(f"{API}/brief")).text
    brief = await investigator.get(f"{API}/brief")
    assert brief.status_code == 200
    assert CANARY not in brief.text


async def test_a_viewer_projection_cannot_be_saved(settings: Settings, canary: Canary) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            workspace = await load_workspace(session, ontology=False)
            viewer = ViewerWorkspace.model_validate(workspace.model_dump())
            with pytest.raises(TypeError, match="A viewer projection cannot be saved"):
                await save_workspace(session, viewer)  # pyright: ignore[reportArgumentType]
    finally:
        await database.close()
