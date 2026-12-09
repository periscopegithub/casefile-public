from typing import Final

import httpx
import org_fixture
import pytest
from qa_graph import load_qa_graph

from harbor.config import Settings
from harbor.database import Database
from harbor.schemas import Hypothesis, Workspace
from harbor.store import load_workspace, save_workspace
from harbor.worker import run_worker

pytestmark: Final = pytest.mark.anyio

HYPOTHESIS: Final = Hypothesis(
    id="H1",
    title="Northwind Trading funds Blue Line Shipping",
    statement="Account 001 may pay for the partnership.",
    supporting=["E2", "E4"],
    contradicting=["E3"],
)


async def brief_workspace(client: httpx.AsyncClient, settings: Settings) -> Workspace:
    await load_qa_graph(settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            value = await load_workspace(session, locked=True, ontology=False)
            await save_workspace(session, value.model_copy(update={"hypotheses": [HYPOTHESIS]}))
    finally:
        await database.close()
    note = await client.post("/api/notes", json={"body": "Ask Harbour Bank for statements."})
    assert note.status_code == 200, note.text
    proposal = await client.post(
        "/api/proposals",
        json={
            "title": "Check account 001",
            "action": "create_task",
            "expected_version": 1,
            "evidence_ids": ["E2"],
            "idempotency_key": "brief-task-01",
        },
    )
    assert proposal.status_code == 200, proposal.text
    review = await client.post(
        f"/api/proposals/{proposal.json()['id']}/review",
        json={"decision": "approved"},
        headers=await org_fixture.approver(settings),
    )
    assert review.status_code == 200, review.text
    run = await client.post(
        "/api/runs", json={"question": "Who owns account 001?", "mode": "evidence_search"}
    )
    assert run.status_code == 202, run.text
    await run_worker(settings, once=True)
    response = await client.get("/api/workspace")
    assert response.status_code == 200, response.text
    return Workspace.model_validate_json(response.content)


async def test_hypotheses_notes_and_tasks_stay_in_the_workspace_aggregate(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given the QA graph with a hypothesis, then a note and an approved task added under /api
    # When the workspace is read
    value = await brief_workspace(client, settings)

    # Then the aggregate holds all three next to the four sources
    assert [h.id for h in value.hypotheses] == ["H1"]
    assert [n.body for n in value.notes] == ["Ask Harbour Bank for statements."]
    assert [t.title for t in value.tasks] == ["Check account 001"]
    assert len(value.evidence) == 4
    assert value.runs[0].status == "completed"


async def test_brief_is_the_ontograph_workspace_brief(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given the QA graph with a hypothesis, a note, an approved task and a completed run
    await brief_workspace(client, settings)

    # When the brief is downloaded
    response = await client.get("/api/brief")

    # Then it is a Markdown brief titled Ontograph brief, with the counts and the sections
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/markdown")
    text = response.text
    assert text.startswith("# Ontograph brief\n")
    assert "\n## Counts\n\n- Hypotheses: 1\n- Approved tasks: 1\n- Evidence items: 4\n" in text
    for heading in [
        "## Hypotheses (not established facts)",
        "## Investigation runs (unreviewed outputs)",
        "## Approved tasks",
        "## Notes",
        "## Source index",
    ]:
        assert f"\n{heading}\n" in text
    assert "### Northwind Trading funds Blue Line Shipping" in text
    assert "Supports: E2, E4" in text
    assert "Check account 001" in text
    assert "Ask Harbour Bank for statements." in text
    assert "- E4: Partnership announcement; lines 1-end; normalized SHA256 " in text
    assert "case" not in text.lower()


async def test_empty_workspace_brief_counts_nothing(client: httpx.AsyncClient) -> None:
    # Given a fresh workspace; when the brief is downloaded
    response = await client.get("/api/brief")

    # Then it still carries the Ontograph heading and zero counts
    assert response.status_code == 200, response.text
    assert response.text.startswith("# Ontograph brief\n")
    for line in ["- Hypotheses: 0", "- Approved tasks: 0", "- Evidence items: 0"]:
        assert line in response.text.splitlines()
    assert "case" not in response.text.lower()
