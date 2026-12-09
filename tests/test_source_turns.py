"""Task 15: a turn is hidden when any reference's source is unreadable (D-15, D-16)."""

import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from qa_graph import load_qa_graph
from test_approval_paths import ok, summary_run
from test_organisation_ai import clients_for

from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalResult,
    AnalyticalToolCall,
    AnalyticalToolTrace,
    AnalyticalTrace,
    ComparisonReference,
    EvidenceReference,
    SourceReference,
    SummaryReference,
)
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.schemas import Citation, Finding, Investigation, Run, ToolStep
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
BASE: Final = "/api/conversations"
ROOT: Final = Path(__file__).parent
SCRIPTED: Final = ROOT / "qa_profiles" / "scripted.yml"
NOTICE: Final = "This turn is no longer available."
NO_TURN: Final = {"detail": "Conversation turn not found"}
NO_CONVERSATION: Final = {"detail": "Conversation not found"}
HIDDEN_QUESTION: Final = "QA:fixture_search Northwind Trading staff list zebrafinch"
VISIBLE_QUESTION: Final = "QA:fixture_search Harbour Bank account opening record kestrel"
SPF_WORDS: Final = ("Northwind", "E1", "seed-spf", "zebrafinch", "staff list")
REASON_WORDS: Final = re.compile(
    r"withh|hidden|hide|restrict|access|mark|permission|redact|clearance", re.IGNORECASE
)


@dataclass(frozen=True)
class Chat:
    config: Settings
    clients: Clients
    requests: Path


@pytest.fixture
async def chat(settings: Settings, org: org_fixture.Org, tmp_path: Path) -> AsyncIterator[Chat]:
    requests = tmp_path / "requests.jsonl"
    overlay = tmp_path / "scripted.yml"
    overlay.write_text(
        SCRIPTED.read_text(encoding="utf-8") + f"    config:\n      requests: {requests}\n",
        encoding="utf-8",
    )
    config = org_fixture.development_settings(settings).model_copy(
        update={
            "personal_ai_enabled": True,
            "ai_admin_ids": "local-developer",
            "assistant_profile_patch": overlay,
        }
    )
    await load_qa_graph(config)
    tokens = {sid: org_fixture.token_for(config, sid) for sid in org_fixture.D16_STAFF_IDS}
    async with clients_for(config, tokens) as clients:
        yield Chat(config, clients.__getitem__, requests)


async def access(settings: Settings, op: str, team_id: str, source_id: str) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            change = org_fixture.grant_source if op == "grant" else org_fixture.revoke_source
            await change(session, team_id, source_id)
    finally:
        await database.close()


async def conversation(client: httpx.AsyncClient) -> str:
    return f"{BASE}/{ok(await client.post(BASE, json={'title': 'Harbour'}), 201)['id']}"


async def ask(
    chat: Chat, client: httpx.AsyncClient, url: str, question: str, mode: str = "personal"
) -> tuple[str, dict[str, Any]]:
    body = {"question": question, "mode": mode, "request_id": str(uuid4())}
    sent = ok(await client.post(f"{url}/turns", json=body), 202)
    await run_worker(chat.config, once=True)
    detail = ok(await client.get(url))
    [shown] = [t for t in detail["turns"] if t["id"] == sent["id"]]
    assert shown["run"]["status"] == "completed", shown
    return sent["id"], body


def hidden_entry(turn_id: str, sequence: int) -> dict[str, Any]:
    return {"id": turn_id, "sequence": sequence, "hidden": True, "notice": NOTICE}


async def test_a_turn_citing_an_unreadable_source_is_replaced_by_the_notice(chat: Chat) -> None:
    # Given ana's personal turn, which cites E1 from seed-spf
    ana = chat.clients("ana")
    url = await conversation(ana)
    turn_id, _ = await ask(chat, ana, url, HIDDEN_QUESTION)
    before = ok(await ana.get(url))
    references = before["turns"][0]["run"]["analytical_result"]["references"]
    assert references[0]["evidence_id"] == "E1"
    assert "Northwind" in str(before)

    # When T0003 stops reading seed-spf
    await access(chat.config, "revoke", "T0003", "seed-spf")
    after = await ana.get(url)

    # Then the turn keeps its place as the neutral notice, naming nothing of what it held
    assert after.status_code == 200, after.text
    detail = after.json()
    assert detail["turns"] == [hidden_entry(turn_id, 1)]
    assert [word for word in SPF_WORDS if word in after.text] == []
    assert detail.get("last_sequence") == before.get("last_sequence")


@dataclass(frozen=True)
class Planted:
    run: Run
    retrieved: list[str] | None = None
    selected: list[str] | None = None
    trace: tuple[AnalyticalToolTrace, ...] = ()


def answer(*references: Any) -> AnalyticalResult:
    return AnalyticalResult(
        interpretation="The records say so.",
        claims=(),
        limitations=(),
        abstained=False,
        references=references,
    )


def run_of(mode: str = "evidence_search", **fields: Any) -> Run:
    return Run(
        id=str(uuid4()),
        question="Who works for Blue Line Shipping?",
        status="completed",
        mode=mode,  # pyright: ignore[reportArgumentType]
        created_at="2026-03-01T00:00:00+00:00",
        model="test-model" if mode == "personal" else "",
        analytical_context=AnalyticalContext() if mode == "personal" else None,
        **fields,
    )


async def hidden_summary(chat: Chat) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """cara's ready summary run over her own upload, whose source T0001 ana can't read."""
    summary_id, run = await summary_run(chat.clients, chat.config, "cara")
    cara = chat.clients("cara")
    revision = ok(
        await cara.get(f"/api/datasets/{run['dataset_id']}/revisions/{run['input_revision_id']}")
    )
    return summary_id, run, revision


async def planted(kind: str, chat: Chat) -> Planted:
    evidence = EvidenceReference(
        id="ref-1", evidence_id="E3", quote="Ben Tan works for Blue Line Shipping", locator="0"
    )
    match kind:
        case "retrieved-evidence":
            return Planted(run_of(), retrieved=["E3"])
        case "step-evidence":
            step = ToolStep(tool="search_evidence", summary="1 hit", evidence_ids=["E3"])
            return Planted(run_of(steps=[step]), retrieved=[])
        case "finding-citation":
            cited = Citation(evidence_id="E3", quote="Ben Tan works for Blue Line", locator="0")
            result = Investigation(
                summary="Ben works there.",
                findings=[Finding(statement="Ben", kind="source_assertion", citations=[cited])],
                alternatives=[],
                gaps=[],
                next_steps=[],
            )
            return Planted(run_of(result=result), retrieved=[])
        case "analytical-evidence":
            return Planted(run_of("personal", analytical_result=answer(evidence)))
        case "upload":
            _, run, revision = await hidden_summary(chat)
            source = SourceReference(
                id="ref-1",
                dataset_id=run["dataset_id"],
                revision_id=revision["id"],
                upload_id=revision["upload_id"],
                source_sha256=revision["source_sha256"],
                row_number=1,
                locator="row 1",
                quote="Cara Freight",
            )
            return Planted(run_of("personal", analytical_result=answer(source)))
        case "summary-run":
            summary_id, run, _ = await hidden_summary(chat)
            reference = SummaryReference(
                id="ref-1",
                summary_id=summary_id,
                run_id=run["id"],
                input_revision_id=run["input_revision_id"],
                result_sha256=run["result_sha256"],
                group_index=0,
                group_key="Singapore",
                measure="Rows",
                value=1,
                contributing_count=1,
                missing_count=0,
                null_count=0,
                unit="count",
            )
            return Planted(run_of("personal", analytical_result=answer(reference)))
        case "comparison":
            summary_id, run, _ = await hidden_summary(chat)
            reference = ComparisonReference(
                id="ref-1",
                summary_id=summary_id,
                earlier_run_id=run["id"],
                later_run_id=run["id"],
                group_key="Singapore",
                measure="Rows",
                earlier=1,
                later=1,
                difference="0",
                change="unchanged",
                unit="count",
            )
            return Planted(run_of("personal", analytical_result=answer(reference)))
        case "selected-object":
            return Planted(run_of(), retrieved=[], selected=["O2"])
        case "graph-tool-object":
            step = AnalyticalToolTrace(
                sequence=1,
                call=AnalyticalToolCall(tool="analyze_path", object_id="P1", other_object_id="O2"),
                output_sha256="0" * 64,
                reference_ids=(),
            )
            return Planted(run_of("personal", analytical_result=answer()), trace=(step,))
        case _:
            raise AssertionError(kind)


async def store_turn(
    settings: Settings, conversation_id: str, sequence: int, owner: str, plant: Planted
) -> str:
    run = plant.run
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
                    sequence=sequence,
                    request_id=str(uuid4()),
                    selected_ids=plant.selected or [],
                    retrieved_evidence_ids=plant.retrieved,
                )
            )
            if run.mode == "personal":
                trace = AnalyticalTrace(
                    run_id=run.id,
                    user_id=owner,
                    model=run.model,
                    context=AnalyticalContext(),
                    tools=plant.trace,
                    outcome="completed",
                    connection_generation="test-generation",
                )
                session.add(
                    AnalyticalTraceRow(
                        run_id=run.id, user_id=owner, payload_json=trace.model_dump_json()
                    )
                )
    finally:
        await database.close()
    return run.id


KINDS: Final = (
    "retrieved-evidence",
    "step-evidence",
    "finding-citation",
    "analytical-evidence",
    "upload",
    "summary-run",
    "comparison",
    "selected-object",
    "graph-tool-object",
)


@pytest.mark.parametrize("kind", KINDS)
async def test_a_turn_is_hidden_by_each_kind_of_reference(chat: Chat, kind: str) -> None:
    # Given ana's conversation holding a stored turn whose one reference she can't read, then
    # a turn that refers to nothing
    ana = chat.clients("ana")
    url = await conversation(ana)
    conversation_id = url.rsplit("/", 1)[1]
    hidden = await store_turn(chat.config, conversation_id, 1, "ana", await planted(kind, chat))
    plain = await store_turn(chat.config, conversation_id, 2, "ana", Planted(run_of(), []))

    # When she reads the conversation
    detail = ok(await ana.get(url))

    # Then the first turn is the notice and the second is shown whole
    assert detail["turns"][0] == hidden_entry(hidden, 1)
    assert [(t["id"], "run" in t) for t in detail["turns"]] == [(hidden, False), (plain, True)]


async def test_a_hidden_turn_shows_again_when_access_returns(chat: Chat) -> None:
    # Given ana's turn citing E1, as she read it before T0003 lost seed-spf
    ana = chat.clients("ana")
    url = await conversation(ana)
    await ask(chat, ana, url, HIDDEN_QUESTION)
    before = ok(await ana.get(url))["turns"]
    await access(chat.config, "revoke", "T0003", "seed-spf")
    assert "run" not in ok(await ana.get(url))["turns"][0]

    # When T0003 reads seed-spf again
    await access(chat.config, "grant", "T0003", "seed-spf")

    # Then the whole turn is back, unchanged
    assert ok(await ana.get(url))["turns"] == before


async def test_a_hidden_turns_trace_cancel_and_rerun_answer_like_an_unknown_turn(
    chat: Chat,
) -> None:
    # Given ana's turn citing E1, hidden since T0003 lost seed-spf
    ana = chat.clients("ana")
    url = await conversation(ana)
    turn_id, body = await ask(chat, ana, url, HIDDEN_QUESTION)
    await access(chat.config, "revoke", "T0003", "seed-spf")
    unknown = str(uuid4())

    # When she reads its trace, cancels it, replays its request and edits or reruns it
    pairs = {
        "trace": (
            await ana.get(f"{url}/turns/{turn_id}/trace"),
            await ana.get(f"{url}/turns/{unknown}/trace"),
        ),
        "cancel": (
            await ana.post(f"{url}/turns/{turn_id}/cancel"),
            await ana.post(f"{url}/turns/{unknown}/cancel"),
        ),
    }
    for relation in ("edit", "regenerate"):
        source = {"question": "QA:fixture_search Harbour Bank", "mode": "personal"}
        pairs[relation] = (
            await ana.post(
                f"{url}/turns",
                json={
                    **source,
                    "request_id": str(uuid4()),
                    "source_turn_id": turn_id,
                    "source_relation": relation,
                },
            ),
            await ana.post(
                f"{url}/turns",
                json={
                    **source,
                    "request_id": str(uuid4()),
                    "source_turn_id": unknown,
                    "source_relation": relation,
                },
            ),
        )
    replay = await ana.post(f"{url}/turns", json=body)

    # Then every answer is the not-found of an unknown turn, byte for byte
    for name, (hidden, other) in pairs.items():
        assert (hidden.status_code, hidden.json()) == (404, NO_TURN), (name, hidden.text)
        assert hidden.content == other.content, name
        assert {k: v for k, v in hidden.headers.items() if k != "date"} == {
            k: v for k, v in other.headers.items() if k != "date"
        }, name
    assert (replay.status_code, replay.json()) == (404, NO_TURN)


async def test_later_turns_never_receive_a_hidden_turn_as_context(chat: Chat) -> None:
    # Given ana's turn citing E1, hidden since T0003 lost seed-spf
    ana = chat.clients("ana")
    url = await conversation(ana)
    await ask(chat, ana, url, HIDDEN_QUESTION)
    await access(chat.config, "revoke", "T0003", "seed-spf")
    sent_before = chat.requests.read_text(encoding="utf-8")

    # When she asks again in the same conversation, in both modes
    await ask(chat, ana, url, VISIBLE_QUESTION)
    searched, _ = await ask(
        chat, ana, url, "Who opened the Harbour Bank account?", "evidence_search"
    )

    # Then no model request carries the hidden turn's question or answer
    later = chat.requests.read_text(encoding="utf-8")[len(sent_before) :]
    assert later.count("\n") >= 1
    assert [word for word in ("zebrafinch", "staff list", "Northwind") if word in later] == []

    # And the evidence turn's context counts only the visible earlier turn
    turns = ok(await ana.get(url))["turns"]
    [shown] = [t for t in turns if t["id"] == searched]
    context = next(s for s in shown["run"]["steps"] if s["tool"] == "conversation_context")
    assert "1 prior completed turn" in context["summary"]
    assert "zebrafinch" not in str(turns)


async def test_conversation_search_skips_hidden_turns(chat: Chat) -> None:
    # Given ana's turn citing E1, hidden since T0003 lost seed-spf, and a visible turn
    ana = chat.clients("ana")
    url = await conversation(ana)
    await ask(chat, ana, url, HIDDEN_QUESTION)
    visible, _ = await ask(chat, ana, url, VISIBLE_QUESTION)
    await access(chat.config, "revoke", "T0003", "seed-spf")

    # When she searches her conversations for each turn's own word
    hidden = ok(await ana.get(f"{BASE}/search", params={"q": "zebrafinch"}))
    shown = ok(await ana.get(f"{BASE}/search", params={"q": "kestrel"}))

    # Then only the visible turn is found
    assert hidden == []
    assert [item["turn_id"] for item in shown] == [visible]


async def test_another_users_conversation_is_not_found(chat: Chat) -> None:
    # Given ana's conversation with a turn
    ana = chat.clients("ana")
    url = await conversation(ana)
    await ask(chat, ana, url, VISIBLE_QUESTION)

    # When ben reads it, and an unknown conversation
    for reader in ("ben", "cara"):
        theirs = await chat.clients(reader).get(url)
        unknown = await chat.clients(reader).get(f"{BASE}/{uuid4()}")

        # Then both are the same not-found
        assert (theirs.status_code, theirs.json()) == (404, NO_CONVERSATION), reader
        assert theirs.content == unknown.content


async def test_a_reader_of_every_source_sees_every_turn_without_cues(chat: Chat) -> None:
    # Given cara's personal and evidence turns, which cite seed sources
    cara = chat.clients("cara")
    url = await conversation(cara)
    await ask(chat, cara, url, HIDDEN_QUESTION)
    await ask(chat, cara, url, "Who works for Northwind Trading?", "evidence_search")

    # When she reads the conversation
    turns = ok(await cara.get(url))["turns"]

    # Then every turn is a whole turn, with no source cues
    assert [("run" in t, "hidden" in t) for t in turns] == [(True, False), (True, False)]
    assert [k for t in turns for k in t if k in {"markings", "reference_markings"}] == []


def test_the_notice_names_no_reason() -> None:
    from harbor.chat_contracts import HiddenTurn
    from harbor.source_turns import HIDDEN_TURN_NOTICE

    # Given the hidden-turn notice
    # Then it names no reason a turn could be hidden for
    assert HIDDEN_TURN_NOTICE == NOTICE == HiddenTurn(id="t", sequence=1).notice
    assert REASON_WORDS.search(NOTICE) is None
