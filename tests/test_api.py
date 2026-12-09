from collections.abc import Callable

import httpx
import pytest
from qa_graph import load_qa_graph

from harbor.config import Settings
from harbor.database import Database
from harbor.jobs import claim_job
from harbor.org_rules import NO_TEAM
from harbor.schemas import Workspace
from harbor.worker import process_job

pytestmark = pytest.mark.anyio


async def test_fixture_search_runs_and_approval(
    client: httpx.AsyncClient, settings: Settings, approver: dict[str, str]
) -> None:
    # Given the QA graph in the workspace
    await load_qa_graph(settings)

    # When the workspace is read, then it holds the four sources with their original files
    response = await client.get("/api/workspace")
    assert response.status_code == 200, response.text
    workspace = Workspace.model_validate_json(response.content)
    assert len(workspace.evidence) == 4
    assert all(e.file_sha256 for e in workspace.evidence)
    assert (workspace.meta.title, workspace.meta.version) == ("Ontograph", 1)

    # When the sources are searched for a word, then both account records are found
    search = await client.get("/api/search", params={"q": "account"})
    assert search.status_code == 200, search.text
    assert {"E2", "E3"} <= {item["id"] for item in search.json()}

    # When an evidence search run is queued and the worker processes it
    run = await client.post(
        "/api/runs", json={"question": "Who owns account 001?", "mode": "evidence_search"}
    )
    assert run.status_code == 202, run.text
    database = Database(settings)
    try:
        job = await claim_job(database.sessions, settings)
        assert job is not None
        await process_job(database, settings, job)
    finally:
        await database.close()

    # Then the run completes and its first finding cites the account opening record
    after = Workspace.model_validate_json((await client.get("/api/workspace")).content)
    assert after.runs[0].status == "completed"
    assert after.runs[0].result is not None
    assert after.runs[0].result.findings[0].citations[0].evidence_id == "E2"

    # When a task is proposed, approved, and the approval is sent again
    proposal = await client.post(
        "/api/proposals",
        json={
            "title": "Check account 001",
            "action": "create_task",
            "expected_version": 1,
            "evidence_ids": ["E2"],
            "idempotency_key": "api-test-01",
        },
    )
    assert proposal.status_code == 200, proposal.text
    assert proposal.json()["status"] == "pending"
    review = f"/api/proposals/{proposal.json()['id']}/review"
    reviewed = await client.post(review, json={"decision": "approved"}, headers=approver)
    assert reviewed.status_code == 200, reviewed.text
    await client.post(review, json={"decision": "approved"}, headers=approver)

    # Then the workspace holds one task and its version moved on once
    final = Workspace.model_validate_json((await client.get("/api/workspace")).content)
    assert len(final.tasks) == 1
    assert final.meta.version == 2


async def test_unauthenticated_and_forwarded_requests_are_refused(
    client: httpx.AsyncClient,
) -> None:
    # Given a request without a token and one that came through a tunnel
    # When both read the workspace
    missing = await client.get("/api/workspace", headers={"Authorization": ""})
    forwarded = await client.get("/api/workspace", headers={"CF-Ray": "tunnel-request"})

    # Then the first is asked to sign in and the second is refused as not local
    assert missing.status_code == 401, missing.text
    assert missing.json() == {"detail": "Sign in to access this workspace"}
    assert forwarded.status_code == 403, forwarded.text
    assert forwarded.json() == {"detail": "Development authentication is local-only"}


async def test_the_session_reports_the_user_and_their_team(client: httpx.AsyncClient) -> None:
    # Given the development identity, which harbor init made a system admin in T0001
    # When it reads its session
    response = await client.get("/api/session")

    # Then the session names the user, their Team, and that they administer the Organisation AI
    assert response.status_code == 200, response.text
    assert response.json() == {
        "user": {
            "staff_id": "local-developer",
            "display_name": "Local developer",
            "is_admin": True,
        },
        "team": {
            "id": "T0001",
            "label": "Head office Global Global (T0001)",
            "function": "read_approve",
        },
        "ai_admin": True,
    }


async def test_a_user_without_a_team_cannot_queue_runs_or_add_notes(
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given zoe, a system admin without a Team
    zoe = client_as("zoe")

    # When she queues a run and adds a note
    run = await zoe.post(
        "/api/runs", json={"question": "Who owns account 001?", "mode": "evidence_search"}
    )
    note = await zoe.post("/api/notes", json={"body": "attempt"})

    # Then both are refused until a system admin assigns her a Team
    for refused in (run, note):
        assert refused.status_code == 403, refused.text
        assert refused.json() == {"detail": NO_TEAM}


async def test_a_user_without_a_team_reads_its_session_but_not_objects(
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given zoe, a system admin without a Team
    zoe = client_as("zoe")

    # When she reads her session and the objects
    session = await zoe.get("/api/session")
    objects = await zoe.get("/api/objects")

    # Then the session answers without a Team, and the objects ask for one
    assert session.status_code == 200, session.text
    assert (session.json()["user"]["staff_id"], session.json()["team"]) == ("zoe", None)
    assert objects.status_code == 403, objects.text
    assert objects.json() == {"detail": NO_TEAM}


async def test_original_file_tampering_is_detected(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given the QA graph, with the stored original file of E1 overwritten
    workspace = await load_qa_graph(settings)
    item = next(e for e in workspace.evidence if e.id == "E1")
    (settings.data_dir / "evidence" / item.file_sha256).write_bytes(b"tampered")

    # When E1 is downloaded
    result = await client.get("/api/evidence/E1/download")

    # Then the integrity check refuses it
    assert result.status_code == 409, result.text
