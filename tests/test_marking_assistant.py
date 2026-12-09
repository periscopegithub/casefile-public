from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from marking_seed import CANARY, CANARY_SOURCE, INVESTIGATOR, Canary, plant_canary
from object_set_seed import user_client
from test_organisation_ai import INVESTIGATOR as ORGANISATION_INVESTIGATOR
from test_organisation_ai import grant, organisation, people

from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalToolCall,
    AnalyticalToolTrace,
    AnalyticalTrace,
    PublishedRunRef,
)
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.schemas import AuditEvent, Citation, Finding, Investigation, Run, ToolStep
from harbor.source_policy import SourcePolicy
from harbor.source_turns import HIDDEN_TURN_NOTICE, TurnLineage, trace_allowed
from harbor.store import load_workspace
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
BASE = "/api/conversations"
QUESTION = "What does the canary payload record about the harbour meeting?"
NOT_FOUND = {"detail": "Conversation turn not found"}
NONE: frozenset[str] = frozenset()
SOURCE_STEP = AnalyticalToolTrace(
    sequence=1,
    call=AnalyticalToolCall(tool="contributions", summary_id="SUMMARY-X", run_id="RUN-X"),
    output_sha256="0" * 64,
    reference_ids=("source:" + "0" * 64,),
)


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    return await plant_canary(client, settings)


async def ask(client: httpx.AsyncClient, settings: Settings, url: str, question: str) -> str:
    body = {"question": question, "mode": "evidence_search", "request_id": str(uuid4())}
    sent = await client.post(f"{url}/turns", json=body)
    assert sent.status_code == 202, sent.text
    await run_worker(settings, once=True)
    return sent.json()["id"]


async def retrieved(settings: Settings, turn_id: str) -> list[str] | None:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            row = await session.get(ChatTurnRow, turn_id)
            assert row is not None
            return row.retrieved_evidence_ids
    finally:
        await database.close()


async def clearance(settings: Settings, op: str, member: str = INVESTIGATOR) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            change = org_fixture.grant_source if op == "grant" else org_fixture.revoke_source
            await change(session, await org_fixture.team_of(session, member), CANARY_SOURCE)
    finally:
        await database.close()


async def hidden_turn(
    settings: Settings, investigator: httpx.AsyncClient
) -> tuple[str, dict[str, str], str]:
    await clearance(settings, "grant")
    url = f"{BASE}/{(await investigator.post(BASE, json={})).json()['id']}"
    body = {"question": QUESTION, "mode": "evidence_search", "request_id": str(uuid4())}
    sent = await investigator.post(f"{url}/turns", json=body)
    assert sent.status_code == 202, sent.text
    await run_worker(settings, once=True)
    assert CANARY in (await retrieved(settings, sent.json()["id"]) or [])
    await clearance(settings, "revoke")
    return url, body, sent.json()["id"]


async def set_status(settings: Settings, turn_id: str, status: str) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, turn_id)
            assert job is not None
            job.status = status
    finally:
        await database.close()


async def status_and_audit(settings: Settings, turn_id: str) -> tuple[str, list[AuditEvent]]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            job = await session.get(JobRow, turn_id)
            assert job is not None
            return job.status, (await load_workspace(session, ontology=False)).audit
    finally:
        await database.close()


async def personal_turn(
    settings: Settings,
    conversation_id: str,
    owner: str,
    step: AnalyticalToolTrace,
    retrieved: list[str] | None = None,
    recorded: bool = True,
) -> str:
    run = Run(
        id=str(uuid4()),
        question="Which rows make up the count?",
        status="completed",
        mode="personal",
        created_at="2024-01-01",
        model="test-model",
        analytical_context=AnalyticalContext(),
    )
    trace = AnalyticalTrace(
        run_id=run.id,
        user_id=owner,
        model=run.model,
        context=AnalyticalContext(),
        tools=(step,),
        outcome="completed",
        connection_generation="test-generation",
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            session.add(
                JobRow(
                    id=run.id,
                    user_id=owner,
                    kind="chat",
                    status=run.status,
                    payload_json=run.model_dump_json(),
                )
            )
            await session.flush()
            session.add(
                ChatTurnRow(
                    id=run.id,
                    conversation_id=conversation_id,
                    sequence=1,
                    request_id=str(uuid4()),
                    selected_ids=[],
                    retrieved_evidence_ids=retrieved,
                )
            )
            if recorded:
                session.add(
                    AnalyticalTraceRow(
                        run_id=run.id,
                        user_id=owner,
                        payload_json=trace.model_dump_json(),
                    )
                )
    finally:
        await database.close()
    return run.id


async def test_the_uncleared_assistant_never_retrieves_marked_evidence(
    client: httpx.AsyncClient, settings: Settings, canary: Canary
) -> None:
    held_url = f"{BASE}/{(await client.post(BASE, json={})).json()['id']}"
    held_turn = await ask(client, settings, held_url, QUESTION)
    assert CANARY in (await retrieved(settings, held_turn) or [])
    async with user_client(settings, INVESTIGATOR) as investigator:
        url = f"{BASE}/{(await investigator.post(BASE, json={})).json()['id']}"
        turn = await ask(investigator, settings, url, QUESTION)
        detail = await investigator.get(url)
    assert detail.json()["turns"][0]["run"]["status"] == "completed"
    assert "canary-7f3e" not in detail.text.lower()
    assert CANARY not in (await retrieved(settings, turn) or [])


async def test_revoking_a_clearance_hides_the_turns_it_allowed(
    settings: Settings, canary: Canary
) -> None:
    await clearance(settings, "grant")
    async with user_client(settings, INVESTIGATOR) as investigator:
        url = f"{BASE}/{(await investigator.post(BASE, json={})).json()['id']}"
        first = await ask(investigator, settings, url, QUESTION)
        assert CANARY in (await retrieved(settings, first) or [])
        found = (await investigator.get(f"{BASE}/search", params={"q": "canary payload"})).json()
        assert len(found) == 1
        await clearance(settings, "revoke")
        notice = {"id": first, "sequence": 1, "hidden": True, "notice": HIDDEN_TURN_NOTICE}
        assert (await investigator.get(url)).json()["turns"] == [notice]
        assert (
            await investigator.get(f"{BASE}/search", params={"q": "canary payload"})
        ).json() == []
        second = await ask(investigator, settings, url, "And who attended the meeting?")
        turns = (await investigator.get(url)).json()["turns"]
    assert [t["id"] for t in turns] == [first, second]
    assert turns[0] == notice
    context: dict[str, Any] = next(
        s for s in turns[1]["run"]["steps"] if s["tool"] == "conversation_context"
    )
    assert "0 prior completed turns" in context["summary"]
    assert "canary-7f3e" not in str(turns).lower()


def test_turns_without_lineage_are_judged_by_their_steps_and_citations() -> None:
    # Given a reader who can't see the canary evidence, and a turn stored without retrieval
    # lineage whose retrieval step names it
    seen = TurnLineage(SourcePolicy(frozenset()), NONE | {CANARY}, NONE, {}, NONE, NONE)
    stepped = Run(
        id="r",
        question="q",
        status="completed",
        mode="evidence_search",
        created_at="2024-01-01",
        steps=[ToolStep(tool="evidence_search", summary="q", evidence_ids=[CANARY])],
    )
    # When it is judged with and without lineage, then its step evidence hides it either way
    # (D-16)
    assert not seen.allows(stepped, None)
    assert not seen.allows(stepped, [CANARY])
    # And a turn without steps is hidden only once it cites the canary
    bare = stepped.model_copy(update={"steps": []})
    assert seen.allows(bare, None)
    cited = bare.model_copy(
        update={
            "result": Investigation(
                summary="s",
                findings=[
                    Finding(
                        statement="x",
                        kind="source_assertion",
                        citations=[Citation(evidence_id=CANARY, quote="q", locator="l")],
                    )
                ],
                alternatives=[],
                gaps=[],
                next_steps=[],
            )
        }
    )
    assert not seen.allows(cited, None)


def test_turns_citing_a_marked_comparison_are_hidden() -> None:
    from test_analytical_attribution import comparison

    from harbor.analytical_contracts import AnalyticalResult

    seen = TurnLineage(SourcePolicy(frozenset()), NONE, NONE, {}, NONE | {"later"}, NONE)
    run = Run(
        id="r",
        question="q",
        status="completed",
        mode="personal",
        created_at="2024-01-01",
        analytical_result=AnalyticalResult(
            interpretation="i",
            claims=(),
            limitations=(),
            abstained=True,
            references=(comparison(),),
        ),
    )
    assert not seen.allows(run, [])
    assert TurnLineage(SourcePolicy(frozenset()), NONE, NONE, {}, NONE, NONE).allows(run, [])


@pytest.mark.parametrize("named", ["step run", "compared run", "pinned run"])
def test_a_trace_naming_a_marked_summary_run_is_hidden_without_that_marking(named: str) -> None:
    # Given a trace with no upload rows that names run R, which read an upload in the canary source,
    call = {
        "step run": AnalyticalToolCall(tool="inspect_summary", summary_id="S", run_id="R"),
        "compared run": AnalyticalToolCall(
            tool="compare_summaries", summary_id="S", run_id="R0", other_run_id="R"
        ),
        "pinned run": AnalyticalToolCall(tool="search_evidence", query="ledger"),
    }[named]
    pinned = (PublishedRunRef(summary_id="S", run_id="R"),) if named == "pinned run" else ()
    trace = AnalyticalTrace(
        run_id="T",
        user_id=INVESTIGATOR,
        model="test-model",
        context=AnalyticalContext(runs=pinned),
        tools=(
            AnalyticalToolTrace(
                sequence=1, call=call, output_sha256="0" * 64, reference_ids=("evidence:1",)
            ),
        ),
        outcome="completed",
        connection_generation="test-generation",
    )
    # When it is judged for a reader who can't read that source, so R is among her unreadable
    # runs, and for one who can,
    hidden = trace_allowed(
        TurnLineage(SourcePolicy(frozenset()), NONE, NONE, {}, NONE | {"R"}, NONE), trace
    )
    shown = trace_allowed(
        TurnLineage(SourcePolicy(frozenset({CANARY_SOURCE})), NONE, NONE, {}, NONE, NONE), trace
    )
    # Then only the reader of that source may read it.
    assert (hidden, shown) == (False, True)


async def test_a_replayed_request_id_does_not_return_a_hidden_turn(
    settings: Settings, canary: Canary
) -> None:
    # Given a turn hidden from its asker because their Team no longer reads the canary source.
    async with user_client(settings, INVESTIGATOR) as investigator:
        url, body, _ = await hidden_turn(settings, investigator)
        # When the asker sends the same request id with the identical payload.
        replayed = await investigator.post(f"{url}/turns", json=body)
    # Then the replay finds no turn.
    assert replayed.status_code == 404, replayed.text
    assert replayed.json() == NOT_FOUND


async def test_cancelling_a_hidden_completed_turn_returns_not_found_and_changes_nothing(
    settings: Settings, canary: Canary
) -> None:
    # Given a completed turn hidden from its asker because their Team no longer reads the canary
    # source.
    async with user_client(settings, INVESTIGATOR) as investigator:
        url, _, turn = await hidden_turn(settings, investigator)
        before = await status_and_audit(settings, turn)
        # When the asker cancels it.
        cancelled = await investigator.post(f"{url}/turns/{turn}/cancel")
    # Then the turn is not found and neither its job nor the audit changes.
    assert cancelled.status_code == 404, cancelled.text
    assert cancelled.json() == NOT_FOUND
    assert before[0] == "completed"
    assert await status_and_audit(settings, turn) == before


async def test_cancelling_a_hidden_running_turn_stops_it_before_returning_not_found(
    settings: Settings, canary: Canary
) -> None:
    # Given a hidden turn that is still running, so it is its conversation's one active turn.
    async with user_client(settings, INVESTIGATOR) as investigator:
        url, body, turn = await hidden_turn(settings, investigator)
        await set_status(settings, turn, "running")
        # When the asker cancels it.
        cancelled = await investigator.post(f"{url}/turns/{turn}/cancel")
        status, events = await status_and_audit(settings, turn)
        follow_up = await investigator.post(
            f"{url}/turns", json={**body, "question": "Who attended?", "request_id": str(uuid4())}
        )
    # Then the turn is not found, yet its job is cancelled and the conversation takes a new turn.
    assert cancelled.status_code == 404, cancelled.text
    assert cancelled.json() == NOT_FOUND
    assert status == "cancelled"
    assert (INVESTIGATOR, "chat.cancelled", turn) in {
        (e.actor, e.operation, e.target_id) for e in events
    }
    assert follow_up.status_code == 202, follow_up.text


@pytest.mark.parametrize("status", ["running", "failed"])
async def test_search_status_ignores_hidden_turns(
    settings: Settings, canary: Canary, status: str
) -> None:
    # Given a conversation whose only turn is hidden and still running or failed.
    async with user_client(settings, INVESTIGATOR) as investigator:
        url, _, turn = await hidden_turn(settings, investigator)
        await set_status(settings, turn, status)
        # When the owner lists conversations through search.
        found = await investigator.get(f"{BASE}/search")
    # Then the conversation is listed without a status.
    assert found.status_code == 200, found.text
    assert [(hit["conversation"]["id"], hit["status"]) for hit in found.json()] == [
        (url.rsplit("/", 1)[1], None)
    ]


async def test_trace_with_an_unverifiable_source_reference_is_hidden_under_a_marking_policy(
    settings: Settings, canary: Canary
) -> None:
    # Given an Organisation AI turn with no hidden lineage whose one tool step returned an upload
    # row, which the trace records only as an opaque reference hash.
    config = organisation(settings)
    await grant(config, ORGANISATION_INVESTIGATOR, "investigator")
    async with people(config) as clients:
        investigator = clients["investigator"]
        conversation = (await investigator.post(BASE, json={})).json()["id"]
        turn = await personal_turn(settings, conversation, ORGANISATION_INVESTIGATOR, SOURCE_STEP)
        url = f"{BASE}/{conversation}/turns/{turn}/trace"
        # When its owner reads the trace before and after their Team reads the canary source.
        hidden = await investigator.get(url)
        await clearance(settings, "grant", ORGANISATION_INVESTIGATOR)
        shown = await investigator.get(url)
    # Then the trace is hidden under a source policy and shown to a reader of every source.
    assert hidden.status_code == 404, hidden.text
    assert hidden.json() == NOT_FOUND
    assert shown.status_code == 200, shown.text
    assert shown.json()["tools"][0]["reference_ids"] == list(SOURCE_STEP.reference_ids)


async def test_a_hidden_trace_is_not_found_even_when_its_record_is_missing(
    settings: Settings, canary: Canary
) -> None:
    # Given an Organisation AI turn that retrieved canary evidence and whose trace row is gone.
    config = organisation(settings)
    await grant(config, ORGANISATION_INVESTIGATOR, "investigator")
    async with people(config) as clients:
        investigator = clients["investigator"]
        conversation = (await investigator.post(BASE, json={})).json()["id"]
        turn = await personal_turn(
            settings,
            conversation,
            ORGANISATION_INVESTIGATOR,
            SOURCE_STEP,
            retrieved=[CANARY],
            recorded=False,
        )
        # When its owner, who can't read the canary source, asks for the trace.
        response = await investigator.get(f"{BASE}/{conversation}/turns/{turn}/trace")
    # Then the hidden turn is not found, before the missing record could surface as an error.
    assert response.status_code == 404, response.text
    assert response.json() == NOT_FOUND


async def test_trace_of_a_non_personal_turn_is_not_found(
    settings: Settings, canary: Canary
) -> None:
    # Given a completed evidence-search turn, which keeps no analytical trace.
    async with people(organisation(settings)) as clients:
        reviewer = clients["reviewer"]
        url = f"{BASE}/{(await reviewer.post(BASE, json={})).json()['id']}"
        turn = await ask(reviewer, settings, url, QUESTION)
        # When its owner asks for the trace from this Mac.
        response = await reviewer.get(f"{url}/turns/{turn}/trace")
    # Then the turn is not found rather than a server error.
    assert response.status_code == 404, response.text
    assert response.json() == NOT_FOUND
