import json
import re
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_personal_workflow import BASE, TestConnection, enqueue
from test_personal_workflow import connection as connection
from test_personal_workflow import personal_client as personal_client

from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalToolCall,
    AnalyticalToolResult,
    SummaryReference,
)
from harbor.analytical_references import identify
from harbor.analytical_validation import quantitative_claim
from harbor.assistant.runtime import ACCEPTED_PROMPT_VERSION
from harbor.config import Settings
from harbor.dataset_records import IngestionSession
from harbor.maintenance import export_backup, import_backup
from harbor.personal_auth_types import PersonalStatus
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
MODEL_PROSE = ("published on", "includes 2 accounts", "page 1 of 3")
REFERENCE_ID = re.compile(r"(?:evidence|source|summary|comparison):[0-9a-f]{64}")


def medium_luna(connection: TestConnection, monkeypatch: pytest.MonkeyPatch) -> None:
    original = connection.status

    async def status() -> PersonalStatus:
        return (await original()).model_copy(
            update={"model": "gpt-5.6-luna", "effort": "medium", "time_budget_seconds": 120}
        )

    monkeypatch.setattr(connection, "status", status)


async def test_calculated_answer_with_numeric_model_prose_is_rendered_from_references(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reference = identify(
        SummaryReference(
            id="",
            summary_id="accounts",
            run_id="published-run",
            input_revision_id="approved-revision",
            result_sha256="a" * 64,
            group_index=0,
            group_key='[{"property":"institution","value":"Harbor Bank"}]',
            measure="Accounts",
            value=2,
            contributing_count=2,
            missing_count=0,
            null_count=0,
            unit="count",
        ),
    )

    async def inspect_summary(
        _: IngestionSession, call: AnalyticalToolCall, handler: object = None
    ) -> AnalyticalToolResult:
        assert call.tool == "inspect_summary"
        return AnalyticalToolResult(data={"groups": 1}, references=(reference,))

    monkeypatch.setattr("harbor.analytical_engine.execute_tool", inspect_summary)
    medium_luna(connection, monkeypatch)
    connection.behavior = "numeric_prose"
    connection.tool_arguments = {
        "tool": "inspect_summary",
        "summary_id": "accounts",
        "run_id": "published-run",
    }
    url, run_id, _ = await enqueue(personal_client)
    config = settings.model_copy(update={"personal_ai_enabled": True})
    await run_worker(config, once=True)
    run = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert run["status"] == "completed", run["error"]
    result = run["analytical_result"]
    rendered = quantitative_claim(reference, AnalyticalContext())
    assert result["claims"] == [rendered.model_dump(mode="json")]
    displayed = json.dumps([result["interpretation"], result["limitations"], result["claims"]])
    assert not any(text in displayed for text in MODEL_PROSE)
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["outcome"] == "completed" and trace["dispatches"] == 2
    assert trace["tools"][0]["reference_ids"] == [reference.id]
    assert connection.calls == 2
    archive = settings.data_dir / "calculated-answer.json"
    await export_backup(config, archive)
    await import_backup(restore_settings, archive)
    restored = settings.data_dir / "restored-calculated-answer.json"
    await export_backup(restore_settings, restored)
    assert read_backup(restored).jobs == read_backup(archive).jobs
    assert read_backup(restored).analytical_traces == read_backup(archive).analytical_traces


async def test_displayed_model_prose_with_numbers_still_fails_without_retry(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    medium_luna(connection, monkeypatch)
    connection.behavior = "numeric_prose"
    url, _, _ = await enqueue(personal_client)
    config = settings.model_copy(update={"personal_ai_enabled": True})
    await run_worker(config, once=True)
    run = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert run["status"] == "failed" and run["analytical_result"] is None
    assert run["error"] == (
        "Numeric assertions must use retrieved reference markers, not generated numbers"
    )
    assert connection.calls == 2
    await run_worker(config, once=True)
    assert connection.calls == 2


async def test_rejected_citation_is_recorded_on_the_failed_turn_without_retry(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    connection: TestConnection,
) -> None:
    connection.behavior = "uncited_marker"
    url, run_id, _ = await enqueue(personal_client)
    config = settings.model_copy(update={"personal_ai_enabled": True})
    await run_worker(config, once=True)
    run = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert run["status"] == "failed" and run["analytical_result"] is None
    assert run["error"] == (
        "Answer contains an unsupported inline reference: [[ACC-101]] (not a retrieved reference)"
    )
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["outcome"] == "failed" and trace["dispatches"] == 2
    assert connection.calls == 2
    await run_worker(config, once=True)
    assert connection.calls == 2
    archive = settings.data_dir / "rejected-citation.json"
    await export_backup(config, archive)
    await import_backup(restore_settings, archive)
    restored = settings.data_dir / "restored-rejected-citation.json"
    await export_backup(restore_settings, restored)
    assert read_backup(restored).jobs == read_backup(archive).jobs
    assert [job.error for job in read_backup(archive).jobs if job.id == run_id] == [run["error"]]


async def accept_pins(*_: object) -> None:
    return None


async def pinned(
    _: IngestionSession, call: AnalyticalToolCall
) -> tuple[SimpleNamespace, SimpleNamespace]:
    run = SimpleNamespace(
        summary_id=call.summary_id,
        id=call.run_id,
        reviewed_at="2026-09-29T00:00:00+00:00",
        input_revision_id=f"revision-{call.run_id}",
    )
    names = (SimpleNamespace(name="Accounts"), SimpleNamespace(name="Balance"))
    return run, SimpleNamespace(measures=names)


async def send_pinned(client: httpx.AsyncClient) -> tuple[str, str]:
    created = await client.post(BASE, json={})
    url = f"{BASE}/{created.json()['id']}"
    runs = [{"summary_id": "accounts", "run_id": run} for run in ("older", "later")]
    sent = await client.post(
        url + "/turns",
        json={
            "question": "What does the source state?",
            "mode": "personal",
            "request_id": str(uuid4()),
            "selected_ids": [],
            "analytical_context": {"runs": runs},
        },
    )
    assert sent.status_code == 202, sent.text
    return url, sent.json()["id"]


async def test_pinned_turn_offers_only_the_pinned_measure_names(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[httpx.Request] = []
    original_respond = connection.respond

    async def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return await original_respond(request)

    monkeypatch.setattr("harbor.chat_routes.validate_context", accept_pins)
    monkeypatch.setattr("harbor.assistant.context.published", pinned)
    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as provider:
        connection.transport.http.http = provider
        url, run_id = await send_pinned(personal_client)
        await run_worker(settings.model_copy(update={"personal_ai_enabled": True}), once=True)
    tools = json.loads(requests[0].content)["tools"][0]["tools"][0]
    properties = tools["parameters"]["properties"]
    assert properties["measure"]["enum"] == ["", "Accounts", "Balance"]
    assert properties["run_id"]["enum"] == ["older", "later"]
    assert properties["other_run_id"]["enum"] == ["later"]
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["outcome"] == "completed"
    assert {tool["tool_version"] for tool in trace["tools"]} == {"analytical-tools-v8"}
    assert trace["provider"] == "harbor/model-personal-chatgpt"
    assert trace["tools"] and all(
        tool["plugin"] == "harbor/tool-" + tool["call"]["tool"].replace("_", "-")
        for tool in trace["tools"]
    )


@pytest.mark.parametrize("run,status", [("older", "completed"), ("unselected", "failed")])
async def test_pinned_call_without_summary_id_uses_the_pinned_summary(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    monkeypatch: pytest.MonkeyPatch,
    run: str,
    status: str,
) -> None:
    calls: list[AnalyticalToolCall] = []
    reference = identify(
        SummaryReference(
            id="",
            summary_id="accounts",
            run_id="older",
            input_revision_id="revision-older",
            result_sha256="a" * 64,
            group_index=0,
            group_key='[{"property":"institution","value":"Harbor Bank"}]',
            measure="Accounts",
            value=2,
            contributing_count=2,
            missing_count=0,
            null_count=0,
            unit="count",
        ),
    )

    async def inspect_summary(
        _: IngestionSession, call: AnalyticalToolCall, handler: object = None
    ) -> AnalyticalToolResult:
        calls.append(call)
        return AnalyticalToolResult(data={"groups": 1}, references=(reference,))

    monkeypatch.setattr("harbor.chat_routes.validate_context", accept_pins)
    monkeypatch.setattr("harbor.assistant.context.published", pinned)
    monkeypatch.setattr("harbor.analytical_engine.execute_tool", inspect_summary)
    connection.tool_arguments = {"tool": "inspect_summary", "run_id": run}
    url, run_id = await send_pinned(personal_client)
    await run_worker(settings.model_copy(update={"personal_ai_enabled": True}), once=True)
    turn = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert turn["status"] == status, turn["error"]
    if status == "completed":
        assert [call.summary_id for call in calls] == ["accounts"]
    else:
        assert calls == []
        assert turn["error"] == "Quantitative reference is outside the pinned runs"
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["tools"][0]["call"]["summary_id"] == "accounts"
    assert trace["tools"][0]["refusal"] == (
        None if status == "completed" else "Quantitative reference is outside the pinned runs"
    )


async def test_instructions_cover_handles_comparison_order_and_evidence_listing(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
) -> None:
    requests: list[httpx.Request] = []
    original_respond = connection.respond

    async def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return await original_respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as provider:
        connection.transport.http.http = provider
        url, run_id, _ = await enqueue(personal_client)
        await run_worker(settings.model_copy(update={"personal_ai_enabled": True}), once=True)
    instructions = json.loads(requests[0].content)["input"][0]["content"]
    for phrase in (
        "short id such as R1",
        "run_id = selection A and other_run_id = selection B",
        "search_evidence with an empty query first",
        "if its total is at most 30, read every page",
        "never page through larger collections",
        "use at most four more searches",
        "together in one query, since it matches any of the words",
        "never search generic question words",
        "make all of them together in your next request, then answer",
        "list_summaries does not search evidence",
        "drops your claim wording",
        "shown beside them only if it uses words alone",
        "acknowledged warning ids",
        "Never cite results from a group the question is not about",
        "copied verbatim (such as a phone number)",
        "summary's calculation_basis, which states what its results are computed from",
        "for questions they answer, state them in an abstention without claims, in words only",
        "a time before the earliest pinned run or after the latest",
        "never answer with the pinned runs' own values instead",
    ):
        assert phrase in instructions
    for removed in (
        "list all evidence",
        "even alongside them",
        "(an earlier period, an exchange",
        "no row numbers, locators, identifiers, dates or amounts",
    ):
        assert removed not in instructions
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["outcome"] == "completed"
    assert trace["prompt_version"] == ACCEPTED_PROMPT_VERSION


async def test_model_cites_short_handles_and_results_keep_full_reference_ids(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
) -> None:
    requests: list[httpx.Request] = []
    original_respond = connection.respond

    async def capture(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return await original_respond(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(capture)) as provider:
        connection.transport.http.http = provider
        url, run_id, _ = await enqueue(personal_client)
        await run_worker(settings.model_copy(update={"personal_ai_enabled": True}), once=True)
    outputs = [
        item["output"]
        for item in json.loads(requests[1].content)["input"]
        if item.get("type") == "function_call_output"
    ]
    assert outputs and not any(REFERENCE_ID.search(output) for output in outputs)
    assert json.loads(outputs[0])["references"][0]["id"] == "R1"
    run = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert run["status"] == "completed", run["error"]
    result = run["analytical_result"]
    full = result["references"][0]["id"]
    assert REFERENCE_ID.fullmatch(full)
    assert result["claims"][0] == {
        "interpretation": f"Inspect [[{full}]].",
        "reference_ids": [full],
    }
    trace = (await personal_client.get(url + f"/turns/{run_id}/trace")).json()
    assert trace["tools"][0]["reference_ids"][0] == full
    assert {tool["tool_version"] for tool in trace["tools"]} == {"analytical-tools-v8"}


@pytest.mark.parametrize(
    "behavior,citation", [("unissued_handle", "R9"), ("bracketed_handle", "[[R1]]")]
)
async def test_unissued_or_bracketed_handle_is_rejected_without_retry(
    personal_client: httpx.AsyncClient,
    settings: Settings,
    connection: TestConnection,
    behavior: str,
    citation: str,
) -> None:
    connection.behavior = behavior
    url, _, _ = await enqueue(personal_client)
    config = settings.model_copy(update={"personal_ai_enabled": True})
    await run_worker(config, once=True)
    run = (await personal_client.get(url)).json()["turns"][0]["run"]
    assert run["status"] == "failed" and run["analytical_result"] is None
    assert run["error"] == f'Answer contains a reference that was not retrieved: "{citation}"'
    assert connection.calls == 2
    await run_worker(config, once=True)
    assert connection.calls == 2
