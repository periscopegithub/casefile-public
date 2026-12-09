import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError
from test_chat_backup import read_backup, restore_settings
from test_trigger_backup import rows, write_backup
from test_trigger_engine import evaluate, set_crates
from trigger_support import armed
from type_change_support import BASE, shipping

from harbor.chat_contracts import BackupChatTurn
from harbor.config import Settings
from harbor.import_backup import MaintenanceError
from harbor.main import create_app
from harbor.maintenance import Backup, Envelope, export_backup, import_backup
from harbor.schemas import AssistantOrigin, Proposal, ProposalOrigin, Workspace, WorkspaceMeta
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
_ = (shipping, restore_settings)
CONVERSATIONS = f"{BASE}/conversations"
QUESTION = "How many crates were received?"
EDITED = "How many crates did HL-2 receive?"
# The fields a chat turn had in its archived form before turns could name a source.
TURN_FIELDS = {
    "id",
    "conversation_id",
    "sequence",
    "request_id",
    "selected_ids",
    "retrieved_evidence_ids",
}
TRIGGER = ProposalOrigin(
    trigger_id="flag_high_value", trigger_version=1, firing_id="f-1", on_behalf_of="local-developer"
)
ANSWER = AssistantOrigin(kind="assistant", conversation_id="c", turn_id="t1")
REFUSED = {
    "source in another conversation": "A chat turn's source is in another conversation",
    "later source": "A chat turn's source must be an earlier turn",
    "relation without a turn": "A chat turn's source needs both a turn and a relation",
    "turn without a relation": "A chat turn's source needs both a turn and a relation",
    "missing source": "A chat turn's source is not in the backup",
    "draft from a missing turn": "An assistant draft names a turn not in the backup",
    "draft from another conversation": "An assistant draft names a turn in another conversation",
    "draft from an unfinished answer": "An assistant draft names a turn without a completed answer",
    "draft from another member's answer": "An assistant draft names another member's turn",
    "draft in another member's conversation": "An assistant draft names another member's turn",
    "labelled format 25": (
        "Assistant turn sources and assistant proposal origins need backup format 26"
    ),
}


@dataclass(frozen=True)
class Drafted:
    """A backup with a fired trigger's draft and a draft from an edited turn's answer."""

    path: Path
    conversation: str
    first: str
    edited: str
    elsewhere: str
    proposal: str
    detail: dict[str, Any]


async def started(client: httpx.AsyncClient) -> str:
    created = await client.post(CONVERSATIONS, json={})
    assert created.status_code == 201, created.text
    return created.json()["id"]


async def answered(
    client: httpx.AsyncClient, settings: Settings, conversation: str, text: str, **source: str
) -> dict[str, Any]:
    """Asks a question and lets the worker answer it; returns the turn as its owner reads it."""
    url = f"{CONVERSATIONS}/{conversation}"
    sent = await client.post(
        f"{url}/turns",
        json={"question": text, "mode": "evidence_search", "request_id": str(uuid4()), **source},
    )
    assert sent.status_code == 202, sent.text
    await run_worker(settings, once=True)
    turn = next(t for t in (await client.get(url)).json()["turns"] if t["id"] == sent.json()["id"])
    assert turn["run"]["status"] == "completed", turn
    return turn


@pytest.fixture
async def drafted(shipping: None, client: httpx.AsyncClient, settings: Settings) -> Drafted:
    await armed(client)
    await set_crates(settings, "S1", 150)
    assert await evaluate(settings) == 1
    conversation = await started(client)
    first = await answered(client, settings, conversation, QUESTION)
    edited = await answered(
        client, settings, conversation, EDITED, source_turn_id=first["id"], source_relation="edit"
    )
    elsewhere = await answered(client, settings, await started(client), QUESTION)
    citation = edited["run"]["result"]["findings"][0]["citations"][0]
    workspace = (await client.get(f"{BASE}/workspace")).json()
    draft = await client.post(
        f"{BASE}/proposals",
        json={
            "title": "Check the cited manifest",
            "action": "create_task",
            "expected_version": workspace["meta"]["version"],
            "idempotency_key": str(uuid4()),
            "evidence_ids": [citation["evidence_id"]],
            "quote": citation["quote"],
            "origin": {
                "kind": "assistant",
                "conversation_id": conversation,
                "turn_id": edited["id"],
            },
        },
    )
    assert draft.status_code == 200, draft.text
    detail = (await client.get(f"{CONVERSATIONS}/{conversation}")).json()
    path = settings.data_dir / "assistant-backup.json"
    await export_backup(settings, path)
    return Drafted(
        path=path,
        conversation=conversation,
        first=first["id"],
        edited=edited["id"],
        elsewhere=elsewhere["id"],
        proposal=draft.json()["id"],
        detail=detail,
    )


def sources(backup: Backup) -> dict[str, tuple[str | None, str | None]]:
    return {
        t.id: (t.source_turn_id, t.source_relation)
        for t in backup.chat_turns
        if t.source_turn_id is not None or t.source_relation is not None
    }


def origins(backup: Backup) -> dict[str, ProposalOrigin | AssistantOrigin]:
    return {p.id: p.origin for w in backup.workspaces for p in w.proposals if p.origin is not None}


def with_turn(backup: Backup, turn_id: str, **update: Any) -> Backup:
    turns = [t.model_copy(update=update) if t.id == turn_id else t for t in backup.chat_turns]
    return backup.model_copy(update={"chat_turns": turns})


def with_job(backup: Backup, job_id: str, **update: Any) -> Backup:
    jobs = [j.model_copy(update=update) if j.id == job_id else j for j in backup.jobs]
    return backup.model_copy(update={"jobs": jobs})


def with_origin(backup: Backup, proposal_id: str, **update: Any) -> Backup:
    def redirected(proposal: Proposal) -> Proposal:
        if proposal.id != proposal_id or proposal.origin is None:
            return proposal
        return proposal.model_copy(update={"origin": proposal.origin.model_copy(update=update)})

    workspaces = [
        w.model_copy(update={"proposals": [redirected(p) for p in w.proposals]})
        for w in backup.workspaces
    ]
    return backup.model_copy(update={"workspaces": workspaces})


def tampered(change: str, backup: Backup, drafted: Drafted) -> Backup:
    match change:
        case "source in another conversation":
            return with_turn(backup, drafted.edited, source_turn_id=drafted.elsewhere)
        case "later source":
            return with_turn(
                backup, drafted.first, source_turn_id=drafted.edited, source_relation="edit"
            )
        case "relation without a turn":
            return with_turn(backup, drafted.edited, source_turn_id=None)
        case "turn without a relation":
            return with_turn(backup, drafted.edited, source_relation=None)
        case "missing source":
            return with_turn(backup, drafted.edited, source_turn_id=str(uuid4()))
        case "draft from a missing turn":
            return with_origin(backup, drafted.proposal, turn_id=str(uuid4()))
        case "draft from another conversation":
            return with_origin(backup, drafted.proposal, turn_id=drafted.elsewhere)
        case "draft from an unfinished answer":
            return with_job(backup, drafted.edited, status="failed")
        case "draft from another member's answer":
            return with_job(backup, drafted.edited, user_id="investigator")
        case "draft in another member's conversation":
            conversations = [
                c.model_copy(update={"user_id": "investigator"})
                if c.id == drafted.conversation
                else c
                for c in backup.conversations
            ]
            return backup.model_copy(update={"conversations": conversations})
        case _:
            assert change == "labelled format 25"
            return backup.model_copy(update={"version": 25})


async def test_turn_sources_and_assistant_drafts_round_trip_in_format_26(
    drafted: Drafted, restore_settings: Settings
) -> None:
    # Given a fired trigger's draft, an edited turn and a draft from the edit's answer, backed up.
    snapshot = read_backup(drafted.path)
    print(f"{drafted.path}: version {snapshot.version}")
    # When the backup is restored into an empty database and backed up again.
    await import_backup(restore_settings, drafted.path)
    again = restore_settings.data_dir / "again.json"
    await export_backup(restore_settings, again)
    restored = read_backup(again)
    print(f"{again}: version {restored.version}")
    print(f"restored sources: {sources(restored)}")
    print(f"restored origins: {origins(restored)}")
    # Then both backups use format 26 and hold the same turn sources and draft origins.
    assert (snapshot.version, restored.version) == (26, 26)
    assert sources(snapshot) == {drafted.edited: (drafted.first, "edit")}
    assert sources(restored) == sources(snapshot)
    assert origins(snapshot)[drafted.proposal] == AssistantOrigin(
        kind="assistant", conversation_id=drafted.conversation, turn_id=drafted.edited
    )
    assert {type(origin) for origin in origins(snapshot).values()} == {
        ProposalOrigin,
        AssistantOrigin,
    }
    assert origins(restored) == origins(snapshot)
    # And the owner reads the conversation and the draft's origin as before.
    app = create_app(restore_settings)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            headers={
                "Authorization": f"Bearer {restore_settings.development_token.get_secret_value()}"
            },
        ) as reader:
            detail = await reader.get(f"{CONVERSATIONS}/{drafted.conversation}")
            workspace = await reader.get(f"{BASE}/workspace")
    assert detail.status_code == 200, detail.text
    assert detail.json() == drafted.detail
    assert [t.get("source") for t in detail.json()["turns"]] == [
        None,
        {"relation": "edit", "turn_id": drafted.first, "sequence": 1},
    ]
    proposal = next(p for p in workspace.json()["proposals"] if p["id"] == drafted.proposal)
    assert proposal["origin"] == {
        "kind": "assistant",
        "conversation_id": drafted.conversation,
        "turn_id": drafted.edited,
    }


async def test_a_restore_adds_each_conversation_s_turns_in_order(
    drafted: Drafted, settings: Settings, restore_settings: Settings
) -> None:
    # Given the backup with its turns listed newest first, so an edit comes before its source.
    snapshot = read_backup(drafted.path)
    reversed_turns = snapshot.model_copy(update={"chat_turns": snapshot.chat_turns[::-1]})
    archive = settings.data_dir / "newest-first.json"
    write_backup(archive, reversed_turns.model_dump_json())
    # When it is restored and backed up again.
    await import_backup(restore_settings, archive)
    again = restore_settings.data_dir / "again.json"
    await export_backup(restore_settings, again)
    # Then the turns went back conversation by conversation, each in sequence order.
    order = [(t.conversation_id, t.sequence) for t in read_backup(again).chat_turns]
    assert order == sorted(order)
    assert sources(read_backup(again)) == sources(snapshot)


async def test_a_backup_without_assistant_content_keeps_its_format_and_bytes(
    shipping: None,
    client: httpx.AsyncClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given a fired trigger's draft and an answered question that edits or reruns nothing.
    await armed(client)
    await set_crates(settings, "S1", 150)
    assert await evaluate(settings) == 1
    await answered(client, settings, await started(client), QUESTION)
    # When it is backed up, and backed up again choosing the format as main does.
    current = settings.data_dir / "current.json"
    await export_backup(settings, current)
    monkeypatch.setattr("harbor.assistant_backup.needs_format", lambda *_: False)
    main = settings.data_dir / "main.json"
    await export_backup(settings, main)
    snapshot, payload = read_backup(current), Envelope.model_validate_json(current.read_text())
    print(f"{current}: version {snapshot.version}, {len(current.read_bytes())} bytes")
    print(f"{main}: version {read_backup(main).version}, {len(main.read_bytes())} bytes")
    print(f"identical bytes: {current.read_bytes() == main.read_bytes()}")
    # Then both files hold the same bytes in the trigger format, without assistant fields.
    assert current.read_bytes() == main.read_bytes()
    assert (snapshot.version, read_backup(main).version) == (25, 25)
    assert [type(origin) for origin in origins(snapshot).values()] == [ProposalOrigin]
    turns = json.loads(payload.payload)["chat_turns"]
    assert [set(turn) for turn in turns] == [TURN_FIELDS]
    assert "source_turn_id" not in payload.payload
    assert "source_relation" not in payload.payload
    assert '"kind":"assistant"' not in payload.payload


async def refusal(settings: Settings, archive: Path) -> str | None:
    """Why the restore refused the archive, or None when it restored it."""
    try:
        await import_backup(settings, archive)
    except MaintenanceError as error:
        return str(error)
    return None


async def test_a_restore_refuses_assistant_content_that_does_not_hold_together(
    drafted: Drafted, settings: Settings, restore_settings: Settings
) -> None:
    # Given copies of the backup, each with one turn source, draft origin, job or label broken.
    snapshot = read_backup(drafted.path)
    archives = {change: settings.data_dir / f"broken-{n}.json" for n, change in enumerate(REFUSED)}
    for change, path in archives.items():
        write_backup(path, tampered(change, snapshot, drafted).model_dump_json())
    # When each copy is restored into the empty database.
    refused = {change: await refusal(restore_settings, path) for change, path in archives.items()}
    # Then each restore stops before writing anything and says what does not hold together.
    assert refused == REFUSED
    tables = "SELECT count(*) FROM information_schema.tables WHERE table_schema = current_schema()"
    assert await rows(restore_settings, tables) == [(0,)]


def test_a_turn_source_longer_than_a_turn_id_is_refused_when_read() -> None:
    # Given a backed-up edit whose source id has the 36 characters of a turn id, or 37.
    turn = {
        "id": "t2",
        "conversation_id": "c1",
        "sequence": 2,
        "request_id": "r2",
        "selected_ids": [],
        "source_relation": "edit",
    }
    # When each is read, then only the turn-sized id is accepted.
    assert BackupChatTurn.model_validate({**turn, "source_turn_id": "t" * 36}).source_turn_id
    with pytest.raises(ValidationError):
        BackupChatTurn.model_validate({**turn, "source_turn_id": "t" * 37})


def test_formats_26_and_27_are_read_and_28_is_refused() -> None:
    # Given empty archives that declare formats 26, 27 and 28.
    empty: dict[str, Any] = {
        "workspaces": [],
        "jobs": [],
        "files": {},
        "model_usage": {},
    }
    # When they are read, then formats 26 and 27 are accepted and format 28 is refused.
    assert Backup(version=26, **empty).version == 26
    assert Backup(version=27, **empty).version == 27
    with pytest.raises(ValidationError):
        Backup(version=28, **empty)


@pytest.mark.parametrize(
    ("source", "origin", "needed"),
    [(None, None, False), (None, TRIGGER, False), ("t1", None, True), (None, ANSWER, True)],
)
def test_only_a_turn_source_or_an_assistant_draft_needs_format_26(
    source: str | None, origin: ProposalOrigin | AssistantOrigin | None, needed: bool
) -> None:
    from harbor.assistant_backup import needs_format

    # Given a turn that may edit an earlier one and a draft that may name its origin.
    turns = [
        BackupChatTurn(
            id=turn_id,
            conversation_id="c",
            sequence=sequence,
            request_id=f"request-{sequence}",
            selected_ids=[],
            source_turn_id=named,
            source_relation=None if named is None else "edit",
        )
        for sequence, (turn_id, named) in enumerate([("t1", None), ("t2", source)], start=1)
    ]
    proposal = Proposal(
        id="p1",
        title="Check the cited manifest",
        action="create_task",
        expected_version=1,
        evidence_ids=["E1"],
        proposed_by="local-developer",
        idempotency_key="draft-key-0001",
        origin=origin,
    )
    workspace = Workspace(
        meta=WorkspaceMeta(title="Shipping Lab", description="Synthetic"),
        evidence=[],
        hypotheses=[],
        proposals=[proposal],
    )
    # When the writer picks a format, then only a source or an assistant origin needs 26.
    assert needs_format(turns, [workspace]) is needed
