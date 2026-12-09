from typing import Any
from uuid import uuid4

import httpx
import pytest
from marking_seed import CANARY, INVESTIGATOR, Canary, plant_canary
from object_set_seed import user_client
from pydantic import ValidationError
from test_marking_assistant import (
    BASE,
    NOT_FOUND,
    QUESTION,
    clearance,
    hidden_turn,
    retrieved,
    set_status,
)
from test_objects import seed
from test_organisation_ai import organisation, people
from test_personal_workflow import TestConnection
from test_personal_workflow import connection as connection

from harbor.chat_contracts import BackupChatTurn, SendTurn
from harbor.chat_records import job_context
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.schemas import Run
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
RERUN_CHANGED = {"detail": "This turn can't run again unchanged; use Edit question instead"}
UNFINISHED = {"detail": "Wait for that turn to finish"}
REUSED = {"detail": "Request ID was already used for a different question"}
HALF = "Give both source_turn_id and source_relation, or neither"
QUESTIONS = ("HL-104 manifests", "Why do the quantities differ?", "Which shipment is late?")
EDITED = "Who signed the HL-104 manifest?"
NOTICE = "This turn is no longer available."


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    return await plant_canary(client, settings)


async def conversation(client: httpx.AsyncClient) -> str:
    created = await client.post(BASE, json={})
    assert created.status_code == 201, created.text
    return f"{BASE}/{created.json()['id']}"


def question(text: str, **fields: Any) -> dict[str, Any]:
    return {
        "question": text,
        "mode": "evidence_search",
        "selected_ids": [],
        "request_id": str(uuid4()),
        **fields,
    }


def edit(turn_id: str, text: str) -> dict[str, Any]:
    return question(text, source_turn_id=turn_id, source_relation="edit")


def rerun(turn_id: str, text: str, **fields: Any) -> dict[str, Any]:
    return question(text, source_turn_id=turn_id, source_relation="regenerate", **fields)


async def answered(
    client: httpx.AsyncClient, settings: Settings, url: str, body: dict[str, Any]
) -> dict[str, Any]:
    """Sends a question and lets the worker answer it; returns the turn as it was queued."""
    sent = await client.post(f"{url}/turns", json=body)
    assert sent.status_code == 202, sent.text
    await run_worker(settings, once=True)
    return sent.json()


async def history(settings: Settings, turn_id: str) -> list[str]:
    """The earlier questions the worker gives the model with this turn."""
    database = Database(settings)
    try:
        async with database.sessions() as session:
            job = await session.get(JobRow, turn_id)
            assert job is not None
            return [run.question for run in (await job_context(session, job)).history]
    finally:
        await database.close()


async def stored_source(settings: Settings, turn_id: str) -> tuple[str | None, str | None]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            row = await session.get(ChatTurnRow, turn_id)
            assert row is not None
            return row.source_turn_id, row.source_relation
    finally:
        await database.close()


async def hand_over(settings: Settings, turn_id: str, user_id: str) -> None:
    """Moves a turn's job to another member, as if they had asked it."""
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, turn_id)
            assert job is not None
            job.user_id = user_id
    finally:
        await database.close()


async def store_turns(settings: Settings, url: str, links: list[tuple[str, str | None]]) -> None:
    """Stores answered turns in order, each an edit of the turn it names.

    The API only names an earlier turn of the same conversation; these links are what a crafted
    restore could hold instead.
    """
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for sequence, (turn_id, source) in enumerate(links, start=1):
                run = Run(
                    id=turn_id,
                    question=f"Question {sequence}",
                    status="completed",
                    mode="evidence_search",
                    created_at="2026-10-26T00:00:00+00:00",
                )
                session.add_all(
                    [
                        JobRow(
                            id=turn_id,
                            user_id="local-developer",
                            kind="chat",
                            status="completed",
                            payload_json=run.model_dump_json(),
                        ),
                        ChatTurnRow(
                            id=turn_id,
                            conversation_id=url.rsplit("/", 1)[1],
                            sequence=sequence,
                            request_id=str(uuid4()),
                            selected_ids=[],
                            source_turn_id=source,
                            source_relation="edit" if source else None,
                        ),
                    ]
                )
    finally:
        await database.close()


async def test_an_edit_of_a_finished_turn_comes_last_and_names_its_source(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a conversation with two answered questions.
    await seed(client, settings)
    url = await conversation(client)
    await answered(client, settings, url, question(QUESTIONS[0]))
    second = await answered(client, settings, url, question(QUESTIONS[1], selected_ids=["S001"]))
    # When the second question is edited into a new one.
    sent = await client.post(f"{url}/turns", json=edit(second["id"], QUESTIONS[2]))
    detail = await client.get(url)
    # Then the edit is the third turn, stores its source and shows it with that turn's sequence.
    source = {"relation": "edit", "turn_id": second["id"], "sequence": 2}
    assert sent.status_code == 202, sent.text
    assert (sent.json()["sequence"], sent.json()["source"]) == (3, source)
    assert [turn.get("source") for turn in detail.json()["turns"]] == [None, None, source]
    assert await stored_source(settings, sent.json()["id"]) == (second["id"], "edit")


@pytest.mark.parametrize(("status", "relation"), [("failed", "regenerate"), ("cancelled", "edit")])
async def test_a_failed_or_cancelled_turn_can_be_rerun_or_edited(
    client: httpx.AsyncClient, settings: Settings, status: str, relation: str
) -> None:
    # Given an answered question that then ended as failed or cancelled.
    await seed(client, settings)
    url = await conversation(client)
    first = await answered(client, settings, url, question(QUESTIONS[0]))
    await set_status(settings, first["id"], status)
    # When it is rerun or edited.
    sent = await client.post(
        f"{url}/turns",
        json=question(QUESTIONS[0], source_turn_id=first["id"], source_relation=relation),
    )
    # Then the new turn is queued with its source.
    assert sent.status_code == 202, sent.text
    assert sent.json()["source"] == {"relation": relation, "turn_id": first["id"], "sequence": 1}


@pytest.mark.parametrize(
    "change",
    [{"question": "Why do the quantities differ at all?"}, {"mode": "live"}, {"selected_ids": []}],
)
async def test_a_rerun_must_repeat_the_question_mode_and_objects(
    client: httpx.AsyncClient, settings: Settings, change: dict[str, Any]
) -> None:
    # Given an answered question about one shipment.
    await seed(client, settings)
    url = await conversation(client)
    first = await answered(client, settings, url, question(QUESTIONS[1], selected_ids=["S001"]))
    same = rerun(first["id"], QUESTIONS[1], selected_ids=["S001"])
    # When it is rerun with one part changed, and then exactly as it was asked.
    changed = await client.post(f"{url}/turns", json={**same, **change, "request_id": str(uuid4())})
    turns = (await client.get(url)).json()["turns"]
    repeated = await client.post(f"{url}/turns", json=same)
    # Then only the exact rerun is queued, as a rerun of the first turn.
    assert changed.status_code == 422, changed.text
    assert changed.json() == RERUN_CHANGED
    assert [turn["id"] for turn in turns] == [first["id"]]
    assert repeated.status_code == 202, repeated.text
    assert repeated.json()["source"] == {
        "relation": "regenerate",
        "turn_id": first["id"],
        "sequence": 1,
    }


async def test_a_rerun_repeats_the_objects_in_the_order_the_turn_shows_them(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a question about two objects attached out of their id order.
    await seed(client, settings)
    url = await conversation(client)
    asked = question(QUESTIONS[1], selected_ids=["S001", "P024"])
    first = await answered(client, settings, url, asked)
    turn = next(t for t in (await client.get(url)).json()["turns"] if t["id"] == first["id"])
    shown = [item["id"] for item in turn["selected_objects"]]
    # When it is rerun with the objects exactly as the turn shows them.
    repeated = await client.post(
        f"{url}/turns", json=rerun(first["id"], QUESTIONS[1], selected_ids=shown)
    )
    # Then the turn shows them in the order they were attached, so the rerun is accepted.
    assert shown == ["S001", "P024"]
    assert repeated.status_code == 202, repeated.text


async def test_a_rerun_of_an_organisation_ai_question_must_repeat_its_pinned_runs(
    settings: Settings, connection: TestConnection
) -> None:
    # Given an Organisation AI question the scripted provider answered without pinned runs.
    config = organisation(settings)
    async with people(config) as clients:
        reviewer = clients["reviewer"]
        await seed(reviewer, config)
        url = await conversation(reviewer)
        asked = question("What does the source state?", mode="personal")
        first = await answered(reviewer, config, url, asked)
        same = rerun(first["id"], asked["question"], mode="personal")
        # When it is rerun with a pinned run, and then as it was asked.
        pinned = {"runs": [{"summary_id": "balances", "run_id": "run-1"}]}
        changed = await reviewer.post(
            f"{url}/turns",
            json={**same, "analytical_context": pinned, "request_id": str(uuid4())},
        )
        repeated = await reviewer.post(f"{url}/turns", json=same)
    # Then only the rerun without pinned runs is queued.
    assert changed.status_code == 422, changed.text
    assert changed.json() == RERUN_CHANGED
    assert repeated.status_code == 202, repeated.text
    assert repeated.json()["source"] == {
        "relation": "regenerate",
        "turn_id": first["id"],
        "sequence": 1,
    }


async def test_a_source_in_another_conversation_or_asked_by_someone_else_is_not_found(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given an answered question in another conversation and two in this one, the second of them
    # asked as another member.
    await seed(client, settings)
    url, other = await conversation(client), await conversation(client)
    elsewhere = await answered(client, settings, other, question(QUESTIONS[0]))
    mine = await answered(client, settings, url, question(QUESTIONS[1]))
    theirs = await answered(client, settings, url, question(QUESTIONS[2]))
    await hand_over(settings, theirs["id"], "other-member")
    # When each of those, and a turn id that does not exist, is named as the source of an edit.
    refused = [
        await client.post(f"{url}/turns", json=edit(turn_id, EDITED))
        for turn_id in (elsewhere["id"], theirs["id"], str(uuid4()))
    ]
    accepted = await client.post(f"{url}/turns", json=edit(mine["id"], EDITED))
    # Then only the conversation's own turn is found.
    assert [(r.status_code, r.json()) for r in refused] == [(404, NOT_FOUND)] * 3
    assert accepted.status_code == 202, accepted.text


async def test_a_source_hidden_from_its_asker_is_not_found(
    settings: Settings, canary: Canary
) -> None:
    # Given a turn hidden from its asker by a revoked source.
    async with user_client(settings, INVESTIGATOR) as investigator:
        url, _, turn = await hidden_turn(settings, investigator)
        # When the asker edits it, and reruns it.
        refused = [
            await investigator.post(f"{url}/turns", json=edit(turn, "Who attended the meeting?")),
            await investigator.post(f"{url}/turns", json=rerun(turn, QUESTION)),
        ]
        detail = await investigator.get(url)
    # Then neither finds it, and nothing is queued: the conversation holds only the notice.
    assert [(r.status_code, r.json()) for r in refused] == [(404, NOT_FOUND)] * 2
    assert detail.json()["turns"] == [{"id": turn, "sequence": 1, "hidden": True, "notice": NOTICE}]


@pytest.mark.parametrize("status", ["queued", "running"])
async def test_a_source_still_queued_or_running_must_finish_first(
    client: httpx.AsyncClient, settings: Settings, status: str
) -> None:
    # Given an answered question set back to an unfinished status.
    await seed(client, settings)
    url = await conversation(client)
    first = await answered(client, settings, url, question(QUESTIONS[0]))
    await set_status(settings, first["id"], status)
    # When it is edited, and rerun.
    refused = [
        await client.post(f"{url}/turns", json=edit(first["id"], QUESTIONS[1])),
        await client.post(f"{url}/turns", json=rerun(first["id"], QUESTIONS[0])),
    ]
    # Then both wait for that turn rather than for the conversation's running turn.
    assert [(r.status_code, r.json()) for r in refused] == [(409, UNFINISHED)] * 2


@pytest.mark.parametrize("half", [{"source_turn_id": "a-turn"}, {"source_relation": "edit"}])
async def test_a_source_needs_both_its_turn_and_its_relation(
    client: httpx.AsyncClient, settings: Settings, half: dict[str, str]
) -> None:
    # Given the seeded graph and a conversation.
    await seed(client, settings)
    url = await conversation(client)
    # When a question names half a source, and another explicitly names none.
    refused = await client.post(f"{url}/turns", json=question(QUESTIONS[0], **half))
    neither = await client.post(
        f"{url}/turns", json=question(QUESTIONS[0], source_turn_id=None, source_relation=None)
    )
    # Then half a source is refused, and naming none asks a plain question.
    assert refused.status_code == 422, refused.text
    (error,) = refused.json()["detail"]
    assert error["msg"].endswith(HALF)
    assert neither.status_code == 202, neither.text
    assert "source" not in neither.json()


async def test_a_replay_keeps_its_source_and_any_other_source_is_a_different_question(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given two answered questions and an edit of the second, sent once.
    await seed(client, settings)
    url = await conversation(client)
    first = await answered(client, settings, url, question(QUESTIONS[0]))
    asked = question(QUESTIONS[1])
    second = await answered(client, settings, url, asked)
    request = edit(second["id"], QUESTIONS[2])
    sent = await client.post(f"{url}/turns", json=request)
    # When the edit is replayed as sent, then naming another turn, another relation or none,
    # and the plain second question is replayed as an edit.
    replayed = await client.post(f"{url}/turns", json=request)
    conflicting = [
        await client.post(f"{url}/turns", json=body)
        for body in (
            {**request, "source_turn_id": first["id"]},
            {**request, "source_relation": "regenerate"},
            {**request, "source_turn_id": None, "source_relation": None},
            {**asked, "source_turn_id": first["id"], "source_relation": "edit"},
        )
    ]
    # Then the replay returns the same turn and source, and every other source conflicts.
    assert sent.status_code == 202, sent.text
    assert replayed.status_code == 202, replayed.text
    assert replayed.json() == sent.json()
    assert [(r.status_code, r.json()) for r in conflicting] == [(409, REUSED)] * 4


async def test_the_model_history_leaves_out_the_source_chain_and_keeps_later_turns(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given three answered questions, a rerun of the second and an edit of that rerun,
    await seed(client, settings)
    url = await conversation(client)
    _, second, _ = [await answered(client, settings, url, question(text)) for text in QUESTIONS]
    again = await answered(client, settings, url, rerun(second["id"], QUESTIONS[1]))
    edited = await answered(client, settings, url, edit(again["id"], EDITED))
    # and a plain follow-up after them.
    later = await answered(client, settings, url, question("And when did it arrive?"))
    turns = {turn["id"]: turn for turn in (await client.get(url)).json()["turns"]}
    # When the history each of the last three gives the model is read.
    # Then the rerun leaves out its source, the edit leaves out both, and the follow-up keeps all.
    assert await history(settings, again["id"]) == [QUESTIONS[0], QUESTIONS[2]]
    assert await history(settings, edited["id"]) == [QUESTIONS[0], QUESTIONS[2]]
    assert await history(settings, later["id"]) == [*QUESTIONS, QUESTIONS[1], EDITED]
    # And the worker answered the edit with that shorter history.
    steps = turns[edited["id"]]["run"]["steps"]
    context = next(step for step in steps if step["tool"] == "conversation_context")
    assert "2 prior completed turns" in context["summary"]


async def test_the_source_walk_ends_at_a_cycle_or_a_missing_turn(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given stored turns whose sources form a cycle, and a last one naming a turn that is gone.
    url = await conversation(client)
    await store_turns(
        settings,
        url,
        [("turn-a", "turn-b"), ("turn-b", "turn-a"), ("turn-c", None), ("turn-d", "turn-b")]
        + [("turn-e", "turn-gone")],
    )
    # When the history of the last two is read.
    # Then the walk stops at a turn it has seen, and at the missing one.
    assert await history(settings, "turn-d") == ["Question 3"]
    assert await history(settings, "turn-e") == [f"Question {n}" for n in range(1, 5)]


async def test_the_source_walk_stops_after_100_steps(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given 102 stored turns, each an edit of the one before it.
    url = await conversation(client)
    await store_turns(
        settings, url, [(f"turn-{n}", f"turn-{n - 1}" if n > 1 else None) for n in range(1, 103)]
    )
    # When the last turn's history is read.
    # Then the walk leaves out the 100 turns before it, but not the first.
    assert await history(settings, "turn-102") == ["Question 1"]


async def test_a_source_hidden_later_keeps_its_relation_but_loses_its_sequence(
    settings: Settings, canary: Canary
) -> None:
    # Given a cleared member who asks about the canary and edits that into a question that does
    # not touch it,
    await clearance(settings, "grant")
    async with user_client(settings, INVESTIGATOR) as investigator:
        url = await conversation(investigator)
        first = await answered(investigator, settings, url, question(QUESTION))
        request = edit(first["id"], QUESTIONS[0])
        edited = await answered(investigator, settings, url, request)
        assert CANARY in (await retrieved(settings, first["id"]) or [])
        assert CANARY not in (await retrieved(settings, edited["id"]) or [])
        before = (await investigator.get(url)).json()["turns"]
        # and whose source is then revoked, which hides the first turn.
        await clearance(settings, "revoke")
        # When the member reads the conversation, replays the edit and cancels it.
        detail = await investigator.get(url)
        replayed = await investigator.post(f"{url}/turns", json=request)
        cancelled = await investigator.post(f"{url}/turns/{edited['id']}/cancel")
    # Then the edit still names its source, but no longer its sequence, on every route.
    source = {"relation": "edit", "turn_id": first["id"], "sequence": 1}
    assert [turn.get("source") for turn in before] == [None, source]
    hidden, shown = detail.json()["turns"]
    assert hidden == {"id": first["id"], "sequence": 1, "hidden": True, "notice": NOTICE}
    assert shown["source"] == {**source, "sequence": None}
    assert (replayed.status_code, cancelled.status_code) == (202, 200), cancelled.text
    assert replayed.json()["source"] == cancelled.json()["source"] == shown["source"]


def test_turns_that_name_no_source_keep_their_dumped_form() -> None:
    # Given a question and an archived turn that name no source, and an archived edit.
    request_id = uuid4()
    asked = SendTurn(question=QUESTIONS[0], request_id=request_id)
    plain = BackupChatTurn(
        id="t2", conversation_id="c", sequence=2, request_id="r", selected_ids=[]
    )
    edited = BackupChatTurn(
        id="t3",
        conversation_id="c",
        sequence=3,
        request_id="s",
        selected_ids=[],
        source_turn_id="t2",
        source_relation="edit",
    )
    # When they are dumped.
    # Then the source fields appear only where a source is named.
    assert asked.model_dump(mode="json") == {
        "question": QUESTIONS[0],
        "mode": "evidence_search",
        "analytical_context": None,
        "selected_ids": [],
        "request_id": str(request_id),
    }
    assert plain.model_dump_json() == (
        '{"id":"t2","conversation_id":"c","sequence":2,"request_id":"r","selected_ids":[]}'
    )
    assert edited.model_dump() == {
        **plain.model_dump(),
        "id": "t3",
        "sequence": 3,
        "request_id": "s",
        "source_turn_id": "t2",
        "source_relation": "edit",
    }


def test_a_source_turn_id_longer_than_its_column_is_refused_before_any_lookup() -> None:
    # Given a source id longer than the 36 characters of the turn ids the API makes.
    # When a question names it.
    # Then the contract refuses it, so it can never reach the source column.
    with pytest.raises(ValidationError, match="at most 36 characters"):
        SendTurn(
            question=QUESTIONS[0],
            request_id=uuid4(),
            source_turn_id="t" * 37,
            source_relation="edit",
        )
