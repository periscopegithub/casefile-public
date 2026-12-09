import json
from uuid import uuid4

import httpx
import org_fixture
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from test_objects import seed
from test_personal_workflow import TestConnection

from harbor.analytical_state import authorized_workspace
from harbor.chat_rows import ConversationRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.jobs import claim_job
from harbor.main import create_app
from harbor.org_rules import NO_TEAM
from harbor.schemas import Run
from harbor.worker import process_job, run_worker

pytestmark = pytest.mark.anyio
BASE = "/api/conversations"


async def test_conversation_followup_is_durable_and_not_a_shared_run(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given the seeded graph and a private conversation.
    await seed(client, settings)
    created = await client.post(BASE, json={"title": "Shipment quantity review"})
    assert created.status_code == 201
    url = f"{BASE}/{created.json()['id']}"
    payload = {
        "question": "Why do the quantities differ?",
        "mode": "evidence_search",
        "selected_ids": ["S001"],
        "request_id": str(uuid4()),
    }
    # When a question is retried and then processed by the durable worker.
    sent = await client.post(f"{url}/turns", json=payload)
    assert sent.status_code == 202
    retried = await client.post(f"{url}/turns", json=payload)
    assert retried.json()["id"] == sent.json()["id"]
    await run_worker(settings, once=True)
    # Then a refreshed conversation has cited results without exposing them in shared runs.
    detail = (await client.get(url)).json()
    assert len(detail["turns"]) == 1
    turn = detail["turns"][0]
    assert turn["run"]["status"] == "completed"
    assert turn["selected_objects"][0]["id"] == "S001"
    cited = {c["evidence_id"] for f in turn["run"]["result"]["findings"] for c in f["citations"]}
    assert {"E001", "E002", "E008"} <= cited
    assert (await client.get("/api/workspace")).json()["runs"] == []
    assert all(j["kind"] != "chat" for j in (await client.get("/api/jobs")).json())


async def test_other_owner_cannot_read_send_or_cancel_chat(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    conversation = (await client.post(BASE, json={"title": "Private"})).json()
    url = f"{BASE}/{conversation['id']}"
    payload = {
        "question": "HL-104 manifests",
        "mode": "evidence_search",
        "selected_ids": ["S001"],
        "request_id": str(uuid4()),
    }
    turn = (await client.post(f"{url}/turns", json=payload)).json()
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(ConversationRow, conversation["id"])
            job = await session.get(JobRow, turn["id"])
            assert row and job
            row.user_id = "other-member"
            job.user_id = "other-member"
        assert (await client.get(BASE)).json() == []
        assert (await client.get(url)).status_code == 404
        assert (await client.post(f"{url}/turns", json=payload)).status_code == 404
        assert (await client.post(f"{url}/turns/{turn['id']}/cancel")).status_code == 404
        assert (await client.post(f"/api/runs/{turn['id']}/cancel")).status_code == 404
        assert (await client.get("/api/workspace")).json()["runs"] == []
        assert all(j["kind"] != "chat" for j in (await client.get("/api/jobs")).json())
    finally:
        await database.close()


async def test_chat_rejects_unknown_context_and_conflicting_retry_and_cancels(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    conversation = (await client.post(BASE, json={})).json()
    url = f"{BASE}/{conversation['id']}"
    payload = {
        "question": "HL-104 manifests",
        "mode": "evidence_search",
        "selected_ids": ["foreign-object"],
        "request_id": str(uuid4()),
    }
    assert (await client.post(f"{url}/turns", json=payload)).status_code == 404
    payload["selected_ids"] = ["S001"]
    sent = await client.post(f"{url}/turns", json=payload)
    assert sent.status_code == 202
    conflicting = {**payload, "question": "Different question"}
    assert (await client.post(f"{url}/turns", json=conflicting)).status_code == 409
    turn_id = sent.json()["id"]
    database = Database(settings)
    claimed = await claim_job(database.sessions, settings)
    assert claimed is not None and claimed.id == turn_id
    assert (await client.post(f"{url}/turns/{turn_id}/cancel")).json()["run"][
        "status"
    ] == "cancelled"
    try:
        await process_job(database, settings, claimed)
        cancelled = (await client.get(url)).json()["turns"][0]["run"]
        assert cancelled["status"] == "cancelled" and cancelled["result"] is None
    finally:
        await database.close()


async def test_revoked_editor_cannot_execute_queued_chat(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    conversation = (await client.post(BASE, json={})).json()
    url = f"{BASE}/{conversation['id']}"
    await client.post(
        f"{url}/turns",
        json={
            "question": "HL-104 quantities",
            "mode": "evidence_search",
            "selected_ids": ["S001"],
            "request_id": str(uuid4()),
        },
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.revoke_member(session, "local-developer")
        await run_worker(settings, once=True)
        assert (await client.post(BASE, json={})).status_code == 403
        assert (await client.get(BASE, headers={"Authorization": ""})).status_code == 401
        await org_fixture.member(settings, "local-developer", "reviewer")
        assert (await client.get(url)).json()["turns"][0]["run"]["status"] == "failed"
        async with database.sessions() as session:
            job = await session.scalar(select(JobRow).where(JobRow.kind == "chat"))
            assert job and NO_TEAM in (job.error or "")
    finally:
        await database.close()


async def test_a_local_copilot_job_pins_no_subject_and_is_gated_on_its_staff_id(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a local app, with Organisation AI on and a scripted provider
    connection = TestConnection()
    monkeypatch.setattr("harbor.assistant.models.PersonalConnection", lambda *_: connection)
    config = settings.model_copy(update={"personal_ai_enabled": True})
    app = create_app(config)
    database = Database(config)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12345)),
                base_url="http://127.0.0.1:8010",
                headers={
                    "Authorization": "Bearer " + config.development_token.get_secret_value(),
                    "Origin": "http://127.0.0.1:8010",
                },
            ) as client,
        ):
            await seed(client, config)
            conversation = (await client.post(BASE, json={})).json()
            url = f"{BASE}/{conversation['id']}"

            # When local-developer asks the co-pilot
            sent = await client.post(
                f"{url}/turns",
                json={
                    "question": "What does the source state?",
                    "mode": "personal",
                    "request_id": str(uuid4()),
                    "selected_ids": [],
                },
            )
            assert sent.status_code == 202, sent.text

            # Then the stored payload is the one stored before subjects were pinned: the signed
            # identity is the staff id, so no field is added
            async with database.sessions() as session:
                job = await session.get(JobRow, sent.json()["id"])
            assert job is not None and job.user_id == "local-developer"
            assert "signed_id" not in json.loads(job.payload_json)
            assert Run.model_validate_json(job.payload_json).signed_id is None

            # And the worker gates on the job's staff id, as before, and completes it
            claimed = await claim_job(database.sessions, config)
            assert claimed is not None
            await process_job(database, config, claimed)
            run = (await client.get(url)).json()["turns"][0]["run"]
            assert run["status"] == "completed", run
            assert connection.calls == 2

            # And a job without a pinned subject, under a staff id that is not a local
            # identity, is refused with the local sentence
            stranger = JobRow(
                id=str(uuid4()),
                user_id="ana",
                kind="chat",
                status="running",
                payload_json=job.payload_json,
                attempts=1,
                error=None,
            )
            async with database.sessions() as session:
                with pytest.raises(HTTPException) as refused:
                    await authorized_workspace(session, config, stranger)
            assert (refused.value.status_code, refused.value.detail) == (
                403,
                "Organisation AI is limited to this deployment's local identities",
            )
    finally:
        await connection.http_client.aclose()
        await database.close()
