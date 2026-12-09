from typing import Any
from uuid import uuid4

import httpx
import pytest
from marking_seed import CANARY, CANARY_TEXT, INVESTIGATOR, Canary, plant_canary
from object_set_seed import user_client
from test_analytical_attribution import comparison, summary
from test_marking_assistant import BASE, QUESTION, clearance, retrieved, set_status
from test_objects import seed
from test_organisation_ai import ADMIN, grant, organisation, patch_connection, people
from test_personal_workflow import TestConnection
from test_personal_workflow import connection as connection
from test_write_flatness import counted

from harbor.analytical_contracts import (
    AnalyticalClaim,
    AnalyticalContext,
    AnalyticalResult,
    EvidenceReference,
    SourceReference,
)
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.organisation_ai import STOP_REASONS
from harbor.schemas import Citation, Finding, Investigation, Run, ToolStep
from harbor.source_policy import SourcePolicy
from harbor.source_turns import TurnLineage
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
TURN_KEYS = {"id", "sequence", "selected_objects", "related_objects", "run"}
CUES = {"markings", "reference_markings"}
NOTICE = "This turn is no longer available."
# Statements of one detail request over 20 turns, measured before turns carried marking cues.
RED_BASELINE = 21


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    return await plant_canary(client, settings)


async def conversation(client: httpx.AsyncClient) -> str:
    created = await client.post(BASE, json={})
    assert created.status_code == 201, created.text
    return f"{BASE}/{created.json()['id']}"


async def send(
    client: httpx.AsyncClient, url: str, question: str, mode: str = "evidence_search"
) -> tuple[str, dict[str, Any]]:
    body = {"question": question, "mode": mode, "selected_ids": [], "request_id": str(uuid4())}
    sent = await client.post(f"{url}/turns", json=body)
    assert sent.status_code == 202, sent.text
    return sent.json()["id"], body


async def answered(client: httpx.AsyncClient, settings: Settings, url: str, question: str) -> str:
    turn, _ = await send(client, url, question)
    await run_worker(settings, once=True)
    return turn


def evidence_answer(sequence: int) -> Run:
    citation = Citation(evidence_id=CANARY, quote=CANARY_TEXT, locator="lines 1-end")
    finding = Finding(statement=CANARY_TEXT, kind="source_assertion", citations=[citation])
    return Run(
        id=str(uuid4()),
        question=f"Question {sequence} about the harbour meeting",
        status="completed",
        mode="evidence_search",
        created_at="2026-10-25T00:00:00+00:00",
        model="none",
        result=Investigation(
            summary="Deterministic evidence search. No AI inference or investigative conclusion.",
            findings=[finding],
            alternatives=[],
            gaps=[],
            next_steps=[],
        ),
        steps=[ToolStep(tool="evidence_search", summary="Bounded lexical evidence retrieval")],
    )


def organisation_answer(sequence: int) -> Run:
    """Cites evidence, an upload row, a summary and a comparison, each with its own ids."""
    references = (
        EvidenceReference(
            id=f"evidence:{sequence}", evidence_id=CANARY, quote=CANARY_TEXT, locator="lines 1-end"
        ),
        SourceReference(
            id=f"source:{sequence}",
            dataset_id="banks",
            revision_id=f"revision-{sequence}",
            upload_id=f"upload-{sequence}",
            source_sha256="0" * 64,
            row_number=1,
            locator="row 1",
            quote="Harbor Bank",
        ),
        summary(f"run-{sequence}", 1),
        comparison().model_copy(
            update={
                "id": f"comparison:{sequence}",
                "earlier_run_id": f"older-{sequence}",
                "later_run_id": f"later-{sequence}",
            }
        ),
    )
    return Run(
        id=str(uuid4()),
        question=f"Question {sequence} about the harbour meeting",
        status="completed",
        mode="personal",
        created_at="2026-10-25T00:00:00+00:00",
        model="test-model",
        analytical_context=AnalyticalContext(),
        analytical_result=AnalyticalResult(
            interpretation="The cited records support the answer.",
            claims=(
                AnalyticalClaim(
                    interpretation="See the cited records.",
                    reference_ids=tuple(r.id for r in references),
                ),
            ),
            limitations=(),
            abstained=False,
            references=references,
        ),
    )


async def store_answers(settings: Settings, url: str, count: int) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for sequence in range(1, count + 1):
                run = organisation_answer(sequence) if sequence % 2 else evidence_answer(sequence)
                session.add_all(
                    [
                        JobRow(
                            id=run.id,
                            user_id="local-developer",
                            kind="chat",
                            status="completed",
                            payload_json=run.model_dump_json(),
                        ),
                        ChatTurnRow(
                            id=run.id,
                            conversation_id=url.rsplit("/", 1)[1],
                            sequence=sequence,
                            request_id=str(uuid4()),
                            selected_ids=[],
                            retrieved_evidence_ids=[CANARY],
                        ),
                    ]
                )
    finally:
        await database.close()


@pytest.mark.parametrize("status", ["queued", "running"])
async def test_an_unfinished_turn_carries_no_marking_cues(
    client: httpx.AsyncClient, settings: Settings, canary: Canary, status: str
) -> None:
    # Given an answer that cited the canary, set back to an unfinished status.
    url = await conversation(client)
    turn = await answered(client, settings, url, QUESTION)
    await set_status(settings, turn, status)
    # When its owner reads the conversation, and again once the turn is completed.
    unfinished = (await client.get(url)).json()["turns"][0]
    await set_status(settings, turn, "completed")
    finished = (await client.get(url)).json()["turns"][0]
    # Then neither turn shows a cue, as cues name no data source, nor a failure code.
    assert unfinished["run"]["status"] == status
    assert unfinished.keys() == TURN_KEYS
    assert finished["run"]["status"] == "completed"
    assert finished.keys() == TURN_KEYS


async def test_a_turn_stopped_at_the_tool_call_limit_carries_its_failure_code(
    settings: Settings, connection: TestConnection
) -> None:
    # Given an Organisation AI turn whose scripted provider asks for nine tool calls at once.
    connection.behavior = "excess_tools"
    config = organisation(settings)
    async with people(config) as clients:
        reviewer = clients["reviewer"]
        await seed(reviewer, config)
        url = await conversation(reviewer)
        await send(reviewer, url, "What does the source state?", "personal")
        await run_worker(config, once=True)
        # When its owner reads the conversation.
        detail = await reviewer.get(url)
    # Then the failed turn names the limit beside the stored sentence and shows no cues.
    assert detail.status_code == 200, detail.text
    (shown,) = detail.json()["turns"]
    assert (shown["run"]["status"], shown["run"]["error"]) == (
        "failed",
        "Analytical tool-call limit reached",
    )
    assert shown["failure_code"] == "limit_reached"
    assert not CUES & shown.keys()


async def test_an_administrator_stop_carries_a_failure_code_and_a_user_cancel_does_not(
    settings: Settings, connection: TestConnection, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given an Organisation AI question the AI administrator stops by changing the model,
    config = organisation(settings)
    await grant(config, ADMIN, "investigator")
    async with people(config) as clients:
        reviewer = clients["reviewer"]
        await seed(reviewer, config)
        url = await conversation(reviewer)
        await send(reviewer, url, "What does the source state?", "personal")
        patch_connection(connection, monkeypatch)
        changed = await clients["admin"].post("/api/personal-ai/model", json={"model": "other"})
        assert changed.status_code == 200, changed.text
        # and a later question its owner cancels.
        turn, _ = await send(reviewer, url, "HL-104 manifests")
        cancelled = await reviewer.post(f"{url}/turns/{turn}/cancel")
        # When the owner reads the conversation.
        detail = await reviewer.get(url)
    # Then only the administrator's stop carries a failure code.
    assert cancelled.status_code == 200, cancelled.text
    assert "failure_code" not in cancelled.json()
    stopped, withdrawn = detail.json()["turns"]
    assert (stopped["run"]["status"], stopped["run"]["error"]) == (
        "cancelled",
        STOP_REASONS["model"],
    )
    assert stopped["failure_code"] == "admin_stopped"
    assert (withdrawn["run"]["status"], withdrawn["run"]["error"]) == ("cancelled", None)
    assert "failure_code" not in withdrawn


async def test_last_sequence_includes_the_hidden_turns_at_the_end(
    settings: Settings, canary: Canary
) -> None:
    # Given three turns that never touched the canary, then two that did,
    await clearance(settings, "grant")
    async with user_client(settings, INVESTIGATOR) as investigator:
        url = await conversation(investigator)
        for question in ("HL-104 manifests", "Why do the quantities differ?", "Which is late?"):
            turn = await answered(investigator, settings, url, question)
            assert CANARY not in (await retrieved(settings, turn) or [])
        for _ in range(2):
            turn = await answered(investigator, settings, url, QUESTION)
            assert CANARY in (await retrieved(settings, turn) or [])
        # and the asker's clearance revoked, which hides the last two.
        await clearance(settings, "revoke")
        # When the asker reads the conversation.
        detail = await investigator.get(url)
    # Then the first three show, the hidden two keep their places as the notice alone, and the
    # last sequence still counts them.
    assert detail.status_code == 200, detail.text
    turns = detail.json()["turns"]
    assert [t["sequence"] for t in turns] == [1, 2, 3, 4, 5]
    assert [t.keys() for t in turns[:3]] == [TURN_KEYS] * 3
    assert [t.keys() for t in turns[3:]] == [{"id", "sequence", "hidden", "notice"}] * 2
    assert [(t["hidden"], t["notice"]) for t in turns[3:]] == [(True, NOTICE)] * 2
    assert detail.json()["last_sequence"] == 5


async def test_fields_at_their_default_stay_out_of_the_json(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given the seeded graph without markings and an empty conversation.
    await seed(client, settings)
    url = await conversation(client)
    empty = await client.get(url)
    # When a question is queued, answered and read back.
    body = {"question": "HL-104 manifests", "mode": "evidence_search", "request_id": str(uuid4())}
    queued = await client.post(f"{url}/turns", json=body)
    await run_worker(settings, once=True)
    detail = await client.get(url)
    # Then the turns keep their old keys, and the detail adds only the last sequence.
    assert empty.json().keys() == {"conversation", "turns"}
    assert queued.json().keys() == TURN_KEYS
    assert detail.json().keys() == {"conversation", "turns", "last_sequence"}
    assert detail.json()["last_sequence"] == 1
    (shown,) = detail.json()["turns"]
    assert shown["run"]["status"] == "completed"
    assert shown.keys() == TURN_KEYS


async def test_reading_twenty_turns_adds_at_most_four_statements_for_their_lineage(
    settings: Settings, canary: Canary
) -> None:
    # Given a conversation with one Organisation AI answer and another with 20 answers, half of
    # them citing evidence, an upload row, a summary and a comparison with their own ids.
    async with people(organisation(settings)) as clients:
        reviewer = clients["reviewer"]
        one, twenty = await conversation(reviewer), await conversation(reviewer)
        await store_answers(settings, one, 1)
        await store_answers(settings, twenty, 20)
        # When the owner, who reads every source in use, reads each conversation.
        with counted() as single:
            first = await reviewer.get(one)
        with counted() as statements:
            detail = await reviewer.get(twenty)
    # Then the lineage costs the same few statements however many turns and runs it covers,
    assert (first.status_code, detail.status_code) == (200, 200), detail.text
    assert len(statements) == len(single), (len(single), len(statements))
    assert len(statements) <= RED_BASELINE + 4, len(statements)
    # and no answer carries a cue, as cues name no data source.
    assert [turn.get("markings") for turn in detail.json()["turns"]] == [None] * 20


@pytest.mark.parametrize(
    ("hidden", "selected", "traced"),
    [
        ({"evidence": {CANARY}}, (), ()),
        ({"evidence": {"E-OTHER"}}, (), ()),
        ({"evidence": {"E-NOTED"}}, (), ()),
        ({"uploads": {"upload-rows"}}, (), ()),
        ({"uploads": {"upload-input"}}, (), ()),
        ({"runs": {"plain"}}, (), ()),
        ({"runs": {"later"}}, (), ()),
        ({"records": {"OBJ"}}, ("OBJ",), ()),
        ({"records": {"OBJ"}}, (), ("OBJ",)),
    ],
    ids=[
        "cited evidence",
        "uncited evidence",
        "evidence named in a limitation",
        "upload row named inline",
        "summary input upload",
        "summary run",
        "compared run",
        "selected object",
        "traced object",
    ],
)
def test_an_answer_is_hidden_by_any_reference_the_reader_cannot_see_cited_or_not(
    hidden: dict[str, set[str]], selected: tuple[str, ...], traced: tuple[str, ...]
) -> None:
    # Given an answer holding three evidence items (one only inline, one only in a limitation,
    # one uncited), an upload row, a summary read through its input revision's upload, another
    # summary and a comparison,
    cited = EvidenceReference(id="evidence:cited", evidence_id=CANARY, quote="q", locator="l")
    uncited = cited.model_copy(update={"id": "evidence:uncited", "evidence_id": "E-OTHER"})
    noted = cited.model_copy(update={"id": "evidence:noted", "evidence_id": "E-NOTED"})
    row = SourceReference(
        id="source:row",
        dataset_id="banks",
        revision_id="revision",
        upload_id="upload-rows",
        source_sha256="0" * 64,
        row_number=1,
        locator="row 1",
        quote="Harbor Bank",
    )
    older, plain, change = summary("older", 1), summary("plain", 2), comparison()
    run = Run(
        id="r",
        question="q",
        status="completed",
        mode="personal",
        created_at="2024-01-01",
        analytical_result=AnalyticalResult(
            interpretation="i",
            claims=(
                AnalyticalClaim(
                    interpretation=f"The rows [[{row.id}]] agree.",
                    reference_ids=(cited.id, older.id, plain.id),
                ),
                AnalyticalClaim(interpretation="The count changed.", reference_ids=(change.id,)),
            ),
            limitations=(f"Only [[{noted.id}]] covers March.",),
            abstained=False,
            references=(cited, uncited, noted, row, older, plain, change),
        ),
    )

    def lineage(**unreadable: set[str]) -> TurnLineage:
        return TurnLineage(
            SourcePolicy(frozenset()),
            evidence=frozenset(unreadable.get("evidence", ())),
            uploads=frozenset(unreadable.get("uploads", ())),
            revisions={"input-older": "upload-input"},
            runs=frozenset(unreadable.get("runs", ())),
            records=frozenset(unreadable.get("records", ())),
        )

    # When a lineage holds one record of the answer that the reader can't see, and when it holds
    # only records the answer does not refer to.
    unrelated = lineage(
        evidence={"E-UNRELATED"},
        uploads={"upload-unrelated"},
        runs={"unrelated"},
        records={"OBJ"},
    )
    # Then the one record hides the answer, whether the answer cites it or not, and records the
    # answer does not refer to leave it shown.
    assert not lineage(**hidden).allows(run, None, selected, traced)
    assert unrelated.allows(run, None)
    assert lineage().allows(run, None, ("OBJ",), ("OBJ",))
