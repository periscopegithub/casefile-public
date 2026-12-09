import json
from collections.abc import AsyncIterator
from datetime import timedelta
from uuid import uuid4

import anyio
import httpx
import org_fixture
import pytest
from pydantic import SecretStr
from sqlalchemy import select
from test_objects import seed

from harbor.analytical_contracts import AnalyticalTrace
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.config import Settings
from harbor.database import Database, JobRow, now
from harbor.jobs import claim_job
from harbor.main import create_app
from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import ErrorCode, PersonalStatus
from harbor.personal_transport import PersonalTransport
from harbor.worker import process_job, run_worker

pytestmark = pytest.mark.anyio
BASE = "/api/conversations"


class TestConnection(PersonalConnection):
    __test__ = False

    def __init__(self) -> None:
        self.connected = True
        self.ready = True
        self.model = "test-model"
        self.generation = "test-generation"
        self.calls = 0
        self.behavior = "answer"
        self.paused_reason: str | None = None
        self.tool_arguments: dict[str, str] = {"tool": "search_evidence", "query": "HL-104"}
        self.started = anyio.Event()
        self.http_client = httpx.AsyncClient(transport=httpx.MockTransport(self.respond))
        self.transport = PersonalTransport(http=self.http_client)

    async def status(self) -> PersonalStatus:
        return PersonalStatus(
            connected=self.connected,
            ready=self.connected and self.ready,
            model=self.model,
            generation=self.generation,
            host_id="urn:uuid:" + str(uuid4()),
            paused_reason=self.paused_reason,
            paused_at=1_700_000_000.0 if self.paused_reason else None,
        )

    async def access_token(self, expected_generation: str | None = None) -> SecretStr:
        assert expected_generation == self.generation
        return SecretStr("synthetic-test-token")

    async def disconnect(self) -> PersonalStatus:
        self.connected = False
        self.generation = "disconnected"
        return await self.status()

    async def invalidate(self, expected_generation: str, reason: ErrorCode) -> PersonalStatus:
        assert expected_generation == self.generation
        self.ready = False
        self.generation = "invalidated"
        self.paused_reason = reason.value
        return await self.status()

    async def respond(self, request: httpx.Request) -> httpx.Response:
        self.calls += 1
        self.started.set()
        if self.behavior == "wait":
            await anyio.sleep_forever()
        if self.behavior == "provider_quota":
            return httpx.Response(
                429, json={"error": {"code": "subscription_sharing_usage_limit_exceeded"}}
            )
        body = json.loads(request.content)
        assert body["store"] is False and body["stream"] is True
        assert body.get("text") == (
            None if self.calls == 1 else {"format": {"type": "json_object"}}
        )
        assert body["tool_choice"] == (
            "required" if self.calls == 1 else "none" if self.calls == 4 else "auto"
        )
        if self.behavior == "interrupted":
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text='data: {"type":"response.created"}\n\n',
            )
        output = []
        previous = [item for item in body["input"] if item.get("type") == "function_call_output"]
        searching = self.behavior == "searches_until_told" and body["tool_choice"] != "none"
        if not previous or searching or self.behavior in {"loop", "excess_tools"}:
            for index in range(9 if self.behavior == "excess_tools" else 1):
                output.append(
                    {
                        "type": "function_call",
                        "name": "read_graph",
                        "call_id": f"call-{self.calls}-{index}",
                        "arguments": json.dumps(self.tool_arguments),
                    }
                )
        else:
            references = json.loads(previous[0]["output"])["references"]
            reference = {
                "fabricated": "fabricated",
                "unissued_handle": "R9",
                "bracketed_handle": "[[R1]]",
            }.get(self.behavior, references[0]["id"])
            answer = {
                "interpretation": "The source records a shipment assertion.",
                "claims": [
                    {"interpretation": f"Inspect [[{reference}]].", "reference_ids": [reference]}
                ],
                "limitations": ["This is not an independently verified finding."],
                "abstained": False,
            }
            if self.behavior == "numeric_prose":
                answer |= {
                    "interpretation": "Selected run A was published on 2026-09-29.",
                    "claims": [
                        {
                            "interpretation": f"It includes 2 accounts [[{reference}]].",
                            "reference_ids": [reference],
                        }
                    ],
                    "limitations": ["Only page 1 of 3 was inspected."],
                }
            if self.behavior == "uncited_marker":
                answer["interpretation"] = "The source records shipment [[ACC-101]]."
            output.append(
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": json.dumps(answer)}],
                }
            )
        event = {
            "type": "response.completed",
            "response": {
                "id": "response-test",
                "status": "completed",
                "output": [],
                "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            },
        }
        done_events = "".join(
            "event: response.output_item.done\ndata: "
            + json.dumps({"type": "response.output_item.done", "output_index": index, "item": item})
            + "\n\n"
            for index, item in enumerate(output)
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=done_events + "event: response.completed\ndata: " + json.dumps(event) + "\n\n",
        )


@pytest.fixture
async def connection(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[TestConnection]:
    connection = TestConnection()
    monkeypatch.setattr("harbor.assistant.models.PersonalConnection", lambda *_: connection)
    yield connection
    await connection.http_client.aclose()


@pytest.fixture
async def personal_client(
    settings: Settings, connection: TestConnection
) -> AsyncIterator[httpx.AsyncClient]:
    config = settings.model_copy(update={"personal_ai_enabled": True})
    app = create_app(config)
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
        yield client


async def enqueue(client: httpx.AsyncClient) -> tuple[str, str, dict[str, object]]:
    created = await client.post(BASE, json={})
    assert created.status_code == 201, created.text
    url = f"{BASE}/{created.json()['id']}"
    body: dict[str, object] = {
        "question": "What does the source state?",
        "mode": "personal",
        "request_id": str(uuid4()),
        "selected_ids": [],
    }
    sent = await client.post(url + "/turns", json=body)
    assert sent.status_code == 202, sent.text
    return url, sent.json()["id"], body


async def test_personal_turn_polling_private_trace_and_duplicate_submission(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
) -> None:
    url, run_id, body = await enqueue(personal_client)
    retry = await personal_client.post(url + "/turns", json=body)
    assert retry.json()["id"] == run_id
    assert (
        await personal_client.post(url + "/turns", json={**body, "question": "Changed question"})
    ).status_code == 409
    await run_worker(settings.model_copy(update={"personal_ai_enabled": True}), once=True)
    detail = (await personal_client.get(url)).json()
    run = detail["turns"][0]["run"]
    assert run["status"] == "completed", run
    assert run["analytical_result"]["references"][0]["kind"] == "evidence"
    assert connection.calls == 2
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["dispatches"] == 2 and len(trace["tools"]) == 1
    assert trace["usage"][0]["total_tokens"] == 120
    assert "synthetic-test-token" not in json.dumps(trace)
    workspace = (await personal_client.get("/api/workspace")).json()
    assert workspace["runs"] == []


async def test_the_last_request_of_a_turn_asks_for_an_answer_instead_of_more_tools(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
) -> None:
    connection.behavior = "searches_until_told"
    url, run_id, _ = await enqueue(personal_client)
    await run_worker(settings.model_copy(update={"personal_ai_enabled": True}), once=True)
    run = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert run["status"] == "completed", run
    assert connection.calls == 4
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["dispatches"] == 4 and len(trace["tools"]) == 3


@pytest.mark.parametrize(
    "behavior,maximum", [("fabricated", 2), ("loop", 4), ("excess_tools", 1), ("interrupted", 1)]
)
async def test_invalid_or_unbounded_provider_response_is_terminal(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    behavior: str,
    maximum: int,
) -> None:
    connection.behavior = behavior
    url, _, _ = await enqueue(personal_client)
    config = settings.model_copy(update={"personal_ai_enabled": True})
    await run_worker(config, once=True)
    run = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert run["status"] == "failed" and run["analytical_result"] is None
    assert connection.calls == maximum
    await run_worker(config, once=True)
    assert connection.calls == maximum


async def test_revocation_disconnect_and_uncertain_dispatch_do_not_retry(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
) -> None:
    url, run_id, _ = await enqueue(personal_client)
    config = settings.model_copy(update={"personal_ai_enabled": True})
    database = Database(config)
    try:
        claimed = await claim_job(database.sessions, config)
        assert claimed is not None
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, run_id)
            row = await session.get(AnalyticalTraceRow, run_id)
            assert job and row
            job.lease_until = now() - timedelta(seconds=1)
            trace = AnalyticalTrace.model_validate_json(row.payload_json)
            row.payload_json = trace.model_copy(update={"dispatches": 1}).model_dump_json()
        assert await claim_job(database.sessions, config) is None
        assert (await personal_client.get(url)).json()["turns"][0]["run"]["status"] == "failed"
        assert connection.calls == 0
        url, _, _ = await enqueue(personal_client)
        async with database.sessions.begin() as session:
            await org_fixture.revoke_member(session, "local-developer")
        claimed = await claim_job(database.sessions, config)
        assert claimed
        await process_job(database, config, claimed)
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, "local-developer", "reviewer")
        assert (await personal_client.get(url)).json()["turns"][0]["run"]["status"] == "failed"
        assert connection.calls == 0
        url, _, _ = await enqueue(personal_client)
        assert (await personal_client.post("/api/personal-ai/disconnect")).status_code == 200
        assert (await personal_client.get(url)).json()["turns"][0]["run"]["status"] == "cancelled"
        assert connection.calls == 0
        async with database.sessions() as session:
            assert not list(await session.scalars(select(JobRow).where(JobRow.status == "running")))
    finally:
        await database.close()


@pytest.mark.parametrize("reason", ["quota", "generation", "offline"])
async def test_pre_dispatch_failures_do_not_consume_inference(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    reason: str,
) -> None:
    url, _, _ = await enqueue(personal_client)
    config = settings.model_copy(
        update={
            "personal_ai_enabled": reason != "offline",
            "daily_model_calls": 0 if reason == "quota" else 20,
        }
    )
    if reason == "generation":
        connection.generation = "reconnected-after-queue"
    await run_worker(config, once=True)
    result = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert result["status"] == "failed" and connection.calls == 0


async def test_cancellation_stops_an_in_flight_stream(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
) -> None:
    connection.behavior = "wait"
    url, run_id, _ = await enqueue(personal_client)
    database = Database(settings)
    try:
        job = await claim_job(database.sessions, settings)
        assert job
        with anyio.fail_after(5):
            async with anyio.create_task_group() as group:
                group.start_soon(
                    process_job,
                    database,
                    settings.model_copy(update={"personal_ai_enabled": True}),
                    job,
                )
                await connection.started.wait()
                response = await personal_client.post(url + f"/turns/{run_id}/cancel")
                assert response.status_code == 200
        result = (await personal_client.get(url)).json()["turns"][0]["run"]
        assert result["status"] == "cancelled" and result["analytical_result"] is None
        assert connection.calls == 1
    finally:
        await database.close()


async def test_provider_quota_failure_requires_a_new_connection_test(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
) -> None:
    connection.behavior = "provider_quota"
    url, _, body = await enqueue(personal_client)
    await run_worker(settings.model_copy(update={"personal_ai_enabled": True}), once=True)
    run = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert run["status"] == "failed" and connection.calls == 1
    assert not (await personal_client.get("/api/personal-ai/status")).json()["ready"]
    retry = await personal_client.post(url + "/turns", json={**body, "request_id": str(uuid4())})
    assert retry.status_code == 409 and connection.calls == 1
