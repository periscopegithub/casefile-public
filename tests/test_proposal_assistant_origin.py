import json
from hashlib import sha256
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from test_organisation_ai import INVESTIGATOR as ORGANISATION_INVESTIGATOR
from test_organisation_ai import grant, organisation, people
from type_change_support import (
    BASE,
    EVIDENCE,
    SECRET_SOURCE,
    case_version,
    hide_secret_shipment,
    shipping,
)

from harbor.analytical_contracts import (
    AnalyticalClaim,
    AnalyticalContext,
    AnalyticalResult,
    AnalyticalTrace,
    EvidenceReference,
    SourceReference,
)
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.auth import Identity
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.evidence_files import write_payload
from harbor.proposal_service import submit_proposal
from harbor.requests import ProposalRequest
from harbor.schemas import (
    Citation,
    Evidence,
    Finding,
    Investigation,
    Proposal,
    ProposalOrigin,
    Run,
    ToolStep,
)
from harbor.store import load_workspace, save_workspace
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
_ = shipping
CONVERSATIONS = f"{BASE}/conversations"
QUESTION = "How many crates were received?"
NOT_FOUND = {"detail": "Conversation turn not found"}
UNCITED = {"detail": "The draft's sources must come from the assistant answer"}
REQUEST_ID = "6f1f7c3e-2b8a-4d55-9a44-3c0f2f6b9d10"
WEATHER_TEXT = "Weather log: fog over the harbour at dawn."
WEATHER = Evidence(
    id="E3",
    title="Weather log",
    kind="text",
    content=WEATHER_TEXT,
    occurred_at="2024-03-01",
    sha256=sha256(WEATHER_TEXT.encode()).hexdigest(),
    file_sha256=sha256(WEATHER_TEXT.encode()).hexdigest(),
)
MANIFEST_QUOTE = "HL-2 received 140 crates"
MANIFEST = EvidenceReference(
    id="R1", evidence_id="E1", quote=MANIFEST_QUOTE, locator=EVIDENCE.locator
)
TRIGGER = ProposalOrigin(
    trigger_id="flag_high_value", trigger_version=2, firing_id="f-1", on_behalf_of="local-developer"
)
# Dumped before the assistant origin existed; a trigger's draft must keep these exact bytes.
TRIGGER_DUMP = (
    '{"id":"p-trigger","title":"Review shipment S1","action":"create_task","action_version":1,'
    '"target_id":"","other_id":"","expected_version":3,"evidence_ids":["E1"],"status":"pending",'
    '"proposed_by":"local-developer","reviewed_by":null,"idempotency_key":"trigger-key-0001",'
    '"property_selection":null,"property_change":null,"parameters":{},"citation":null,'
    '"changes":null,"proposed_at":"2026-10-25T09:00:00+00:00","reviewed_at":null,'
    '"origin":{"kind":"trigger","trigger_id":"flag_high_value","trigger_version":2,'
    '"firing_id":"f-1","on_behalf_of":"local-developer"}}'
)


def answer(conversation: str, turn: str) -> dict[str, str]:
    return {"kind": "assistant", "conversation_id": conversation, "turn_id": turn}


async def ask(client: httpx.AsyncClient, settings: Settings) -> tuple[str, dict[str, Any]]:
    conversation = (await client.post(CONVERSATIONS, json={})).json()["id"]
    sent = await client.post(
        f"{CONVERSATIONS}/{conversation}/turns",
        json={"question": QUESTION, "mode": "evidence_search", "request_id": str(uuid4())},
    )
    assert sent.status_code == 202, sent.text
    await run_worker(settings, once=True)
    turn = (await client.get(f"{CONVERSATIONS}/{conversation}")).json()["turns"][-1]
    assert turn["run"]["status"] == "completed"
    return conversation, turn


def citations(turn: dict[str, Any]) -> dict[str, str]:
    findings = turn["run"]["result"]["findings"]
    return {c["evidence_id"]: c["quote"] for f in findings for c in f["citations"]}


async def draft(
    client: httpx.AsyncClient,
    origin: dict[str, Any] | None,
    evidence_ids: list[str],
    quote: str | None = None,
    *,
    key: str | None = None,
) -> httpx.Response:
    workspace = (await client.get(f"{BASE}/workspace")).json()
    payload: dict[str, Any] = {
        "title": "Check the cited manifest",
        "action": "create_task",
        "expected_version": workspace["meta"]["version"],
        "idempotency_key": key or str(uuid4()),
        "evidence_ids": evidence_ids,
    }
    if quote is not None:
        payload["quote"] = quote
    if origin is not None:
        payload["origin"] = origin
    return await client.post(f"{BASE}/proposals", json=payload)


async def proposals(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    response = await client.get(f"{BASE}/workspace")
    assert response.status_code == 200, response.text
    return response.json()["proposals"]


async def add_evidence(settings: Settings, item: Evidence) -> None:
    write_payload(settings.data_dir, item.content.encode())
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            workspace = await load_workspace(session, locked=True)
            await save_workspace(
                session, workspace.model_copy(update={"evidence": [*workspace.evidence, item]})
            )
    finally:
        await database.close()


async def clearance(settings: Settings, op: str, member: str = "investigator") -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            change = org_fixture.grant_source if op == "grant" else org_fixture.revoke_source
            await change(session, await org_fixture.team_of(session, member), SECRET_SOURCE)
    finally:
        await database.close()


async def set_status(settings: Settings, turn_id: str, status: str) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            job = await session.get(JobRow, turn_id)
            assert job is not None
            job.status = status
    finally:
        await database.close()


async def stored_turn(
    settings: Settings, owner: str, conversation: str, run: Run, retrieved: list[str]
) -> str:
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
                    conversation_id=conversation,
                    sequence=1,
                    request_id=REQUEST_ID,
                    selected_ids=[],
                    retrieved_evidence_ids=retrieved,
                )
            )
            if run.mode == "personal":
                trace = AnalyticalTrace(
                    run_id=run.id,
                    user_id=owner,
                    model=run.model,
                    context=AnalyticalContext(),
                    outcome="completed",
                    connection_generation="test-generation",
                )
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


def organisation_run(result: AnalyticalResult) -> Run:
    return Run(
        id=str(uuid4()),
        question="Which crate counts does the manifest record?",
        status="completed",
        mode="personal",
        created_at="2026-10-25T09:00:00+00:00",
        model="scripted-model",
        analytical_context=AnalyticalContext(),
        analytical_result=result,
    )


def organisation_answer(*references: EvidenceReference) -> AnalyticalResult:
    return AnalyticalResult(
        interpretation="The manifest records the received crates.",
        claims=(
            AnalyticalClaim(
                interpretation="The manifest records a crate count [[R1]].", reference_ids=("R1",)
            ),
        ),
        limitations=(),
        abstained=False,
        references=references,
    )


async def test_a_draft_from_a_completed_answer_records_the_assistant_origin(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given the proposer's completed evidence-search turn, which cites the manifest.
    conversation, turn = await ask(client, settings)
    quote = citations(turn)["E1"]
    # When they draft a task citing that source and quoting the answer's first citation.
    response = await draft(client, answer(conversation, turn["id"]), ["E1"], quote)
    # Then the draft is saved with the answer's opaque ids and a server-built citation.
    assert response.status_code == 200, response.text
    created = response.json()
    assert created["origin"] == answer(conversation, turn["id"])
    assert (created["citation"]["evidence_id"], created["citation"]["quote"]) == ("E1", quote)
    assert created["citation"]["sha256"] == EVIDENCE.sha256
    database = Database(settings)
    try:
        async with database.sessions() as session:
            stored = (await load_workspace(session, ontology=False)).proposals
    finally:
        await database.close()
    assert [p.id for p in stored] == [created["id"]]
    assert stored[0].origin is not None
    assert stored[0].origin.model_dump() == answer(conversation, turn["id"])
    # And nothing of the conversation itself travels with the proposal.
    assert QUESTION not in json.dumps(created)


@pytest.mark.parametrize("cited", [["E3"], ["E1", "E3"]])
async def test_a_draft_may_cite_only_the_sources_the_answer_cites(
    shipping: None, client: httpx.AsyncClient, settings: Settings, cited: list[str]
) -> None:
    # Given an evidence-search turn that retrieved the manifest and the weather log but cites
    # only the manifest.
    await add_evidence(settings, WEATHER)
    conversation = (await client.post(CONVERSATIONS, json={})).json()["id"]
    run = Run(
        id=str(uuid4()),
        question=QUESTION,
        status="completed",
        mode="evidence_search",
        created_at="2026-10-25T09:00:00+00:00",
        steps=[ToolStep(tool="evidence_search", summary=QUESTION, evidence_ids=["E1", "E3"])],
        result=Investigation(
            summary="Deterministic evidence search.",
            findings=[
                Finding(
                    statement=MANIFEST_QUOTE,
                    kind="source_assertion",
                    citations=[
                        Citation(evidence_id="E1", quote=MANIFEST_QUOTE, locator=EVIDENCE.locator)
                    ],
                )
            ],
            alternatives=[],
            gaps=[],
            next_steps=[],
        ),
    )
    turn = await stored_turn(settings, "local-developer", conversation, run, ["E1", "E3"])
    # When the proposer drafts from it citing a source it retrieved but did not cite.
    refused = await draft(client, answer(conversation, turn), cited)
    # Then the draft is refused and nothing is proposed; the cited source alone is accepted.
    assert refused.status_code == 422, refused.text
    assert refused.json() == UNCITED
    assert await proposals(client) == []
    accepted = await draft(client, answer(conversation, turn), ["E1"], MANIFEST_QUOTE)
    assert accepted.status_code == 200, accepted.text


async def test_a_draft_from_an_answer_still_quotes_its_first_source_verbatim(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given the proposer's completed answer citing the manifest.
    conversation, turn = await ask(client, settings)
    # When they draft from it with a quote the manifest does not contain.
    response = await draft(
        client, answer(conversation, turn["id"]), ["E1"], "HL-9 received 9 crates"
    )
    # Then the source check still refuses it and nothing is proposed.
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": "The quote must appear in the first cited source"}
    assert await proposals(client) == []


@pytest.mark.parametrize("mismatch", ["user", "conversation", "missing"])
async def test_a_draft_can_start_only_from_the_proposer_s_own_turn(
    shipping: None, client: httpx.AsyncClient, settings: Settings, mismatch: str
) -> None:
    # Given the proposer's answered conversation and an investigator's answered conversation.
    conversation, turn = await ask(client, settings)
    async with user_client(settings, "investigator") as investigator:
        theirs, their_turn = await ask(investigator, settings)
    other = (await client.post(CONVERSATIONS, json={})).json()["id"]
    origin = {
        "user": answer(theirs, their_turn["id"]),
        "conversation": answer(other, turn["id"]),
        "missing": answer(conversation, str(uuid4())),
    }[mismatch]
    # When the proposer names a turn that is not theirs in this conversation.
    response = await draft(client, origin, ["E1"])
    # Then the turn is not found and nothing is proposed.
    assert response.status_code == 404, response.text
    assert response.json() == NOT_FOUND
    assert await proposals(client) == []


async def test_a_hidden_turn_cannot_start_a_draft(
    shipping: None, settings: Settings, client: httpx.AsyncClient
) -> None:
    # Given an investigator's answer that cited secret evidence while their Team read its source.
    await hide_secret_shipment(settings)
    await clearance(settings, "grant")
    async with user_client(settings, "investigator") as investigator:
        conversation, turn = await ask(investigator, settings)
        quotes = citations(turn)
        assert {"E1", "E2"} <= set(quotes)
        await clearance(settings, "revoke")
        # When they draft from it, citing only the source they can still read.
        response = await draft(investigator, answer(conversation, turn["id"]), ["E1"], quotes["E1"])
    # Then the hidden turn is not found and nothing is proposed.
    assert response.status_code == 404, response.text
    assert response.json() == NOT_FOUND
    assert await proposals(client) == []


@pytest.mark.parametrize("status", ["running", "failed", "cancelled"])
async def test_only_a_completed_answer_can_start_a_draft(
    shipping: None, client: httpx.AsyncClient, settings: Settings, status: str
) -> None:
    # Given an answered turn whose job is no longer completed.
    conversation, turn = await ask(client, settings)
    await set_status(settings, turn["id"], status)
    # When the proposer drafts from it, citing its own citation.
    response = await draft(client, answer(conversation, turn["id"]), ["E1"], citations(turn)["E1"])
    # Then the draft is refused as a conflict and nothing is proposed.
    assert response.status_code == 409, response.text
    assert response.json() == {"detail": "Only a completed answer can start a draft"}
    assert await proposals(client) == []


@pytest.mark.parametrize(
    "origin",
    [
        {
            "kind": "trigger",
            "trigger_id": "flag_high_value",
            "trigger_version": 1,
            "firing_id": "f-1",
            "on_behalf_of": "investigator",
        },
        {**answer("c-1", "t-1"), "on_behalf_of": "investigator"},
    ],
)
async def test_a_request_cannot_carry_a_trigger_origin(
    shipping: None, client: httpx.AsyncClient, origin: dict[str, Any]
) -> None:
    # Given a member's request that claims a trigger drafted it.
    # When it is posted.
    response = await draft(client, origin, [])
    # Then the request is invalid and nothing is proposed.
    assert response.status_code == 422, response.text
    assert await proposals(client) == []


async def test_another_member_cannot_open_the_answer_a_draft_names(
    shipping: None, settings: Settings
) -> None:
    # Given a reviewer's Organisation AI answer, a draft started from it, and an investigator who
    # can see that draft.
    config = organisation(settings)
    await grant(config, ORGANISATION_INVESTIGATOR, "investigator")
    async with people(config) as clients:
        owner, member = clients["reviewer"], clients["investigator"]
        conversation = (await owner.post(CONVERSATIONS, json={})).json()["id"]
        run = organisation_run(organisation_answer(MANIFEST))
        turn = await stored_turn(config, "local-developer", conversation, run, ["E1"])
        drafted = await draft(owner, answer(conversation, turn), ["E1"], MANIFEST_QUOTE)
        assert drafted.status_code == 200, drafted.text
        seen = await proposals(member)
        assert [p["origin"] for p in seen] == [answer(conversation, turn)]
        assert run.question not in json.dumps(seen)
        ids = seen[0]["origin"]
        url = f"{CONVERSATIONS}/{ids['conversation_id']}"
        replay = {"question": run.question, "mode": "personal", "request_id": REQUEST_ID}
        for method, path, body in [
            ("GET", url, None),
            ("POST", f"{url}/turns", replay),
            ("POST", f"{url}/turns/{ids['turn_id']}/cancel", None),
            ("GET", f"{url}/turns/{ids['turn_id']}/trace", None),
        ]:
            # When the investigator uses the origin's ids, and the owner does the same.
            refused = await member.request(method, path, json=body)
            allowed = await owner.request(method, path, json=body)
            # Then only the owner reaches the answer.
            assert refused.status_code == 404, (path, refused.text)
            assert refused.json() == {"detail": "Conversation not found"}
            assert run.question not in refused.text
            assert allowed.status_code in {200, 202}, (path, allowed.text)


async def test_a_draft_citing_marked_evidence_is_hidden_from_uncleared_members(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a reviewer's answer citing the secret informant report.
    await hide_secret_shipment(settings)
    conversation, turn = await ask(client, settings)
    quote = citations(turn)["E2"]
    # When the reviewer drafts from it citing that report.
    response = await draft(client, answer(conversation, turn["id"]), ["E2"], quote)
    assert response.status_code == 200, response.text
    # Then an uncleared investigator sees nothing of the draft, its origin or its audit entry.
    async with user_client(settings, "investigator") as investigator:
        hidden = await investigator.get(f"{BASE}/workspace")
    assert hidden.status_code == 200, hidden.text
    assert hidden.json()["proposals"] == []
    assert response.json()["id"] not in hidden.text and '"assistant"' not in hidden.text
    assert [p["origin"] for p in await proposals(client)] == [answer(conversation, turn["id"])]


async def test_an_organisation_ai_draft_may_cite_only_its_cited_evidence_references(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given an Organisation AI answer that retrieved the manifest and the weather log but whose
    # claims cite only the manifest's evidence reference.
    await add_evidence(settings, WEATHER)
    conversation = (await client.post(CONVERSATIONS, json={})).json()["id"]
    run = organisation_run(organisation_answer(MANIFEST))
    turn = await stored_turn(settings, "local-developer", conversation, run, ["E1", "E3"])
    # When the proposer drafts from it citing the retrieved weather log.
    refused = await draft(client, answer(conversation, turn), ["E3"])
    # Then only the cited reference's evidence may be a source.
    assert refused.status_code == 422, refused.text
    assert refused.json() == UNCITED
    accepted = await draft(client, answer(conversation, turn), ["E1"], MANIFEST_QUOTE)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["origin"] == answer(conversation, turn)


def test_an_answer_cites_what_its_reader_sees_cited() -> None:
    from harbor.assistant_origin import cited_evidence_ids

    def evidence(reference_id: str, evidence_id: str) -> EvidenceReference:
        return EvidenceReference(
            id=reference_id, evidence_id=evidence_id, quote="q", locator="lines 1-end"
        )

    row = SourceReference(
        id="S1",
        dataset_id="d",
        revision_id="r",
        upload_id="u",
        source_sha256="0" * 64,
        row_number=1,
        locator="row 1",
        quote="q",
    )
    analytical = organisation_run(
        AnalyticalResult(
            interpretation="Shown first [[R2]].",
            claims=(AnalyticalClaim(interpretation="Claimed [[R1]].", reference_ids=("R1", "S1")),),
            limitations=("Noted [[R4]].",),
            abstained=False,
            references=(
                evidence("R1", "E1"),
                evidence("R2", "E2"),
                evidence("R3", "E3"),
                evidence("R4", "E4"),
                row,
            ),
        )
    )
    assert cited_evidence_ids(analytical) == {"E1", "E2", "E4"}
    searched = Run(
        id="r",
        question="q",
        status="completed",
        mode="evidence_search",
        created_at="2026-10-25",
        steps=[ToolStep(tool="evidence_search", summary="q", evidence_ids=["E5", "E6", "E7"])],
        result=Investigation(
            summary="s",
            findings=[
                Finding(
                    statement=f"x{i}",
                    kind="source_assertion",
                    citations=[Citation(evidence_id=i, quote="q", locator="l")],
                )
                for i in ("E5", "E6")
            ],
            alternatives=[],
            gaps=[],
            next_steps=[],
        ),
    )
    assert cited_evidence_ids(searched) == {"E5", "E6"}
    assert cited_evidence_ids(searched.model_copy(update={"result": None})) == set()


def test_a_trigger_s_draft_dumps_byte_identically() -> None:
    drafted = Proposal(
        id="p-trigger",
        title="Review shipment S1",
        action="create_task",
        expected_version=3,
        evidence_ids=["E1"],
        proposed_by="local-developer",
        idempotency_key="trigger-key-0001",
        proposed_at="2026-10-25T09:00:00+00:00",
        origin=TRIGGER,
    )
    assert drafted.model_dump_json() == TRIGGER_DUMP
    restored = Proposal.model_validate_json(TRIGGER_DUMP)
    assert isinstance(restored.origin, ProposalOrigin)
    assert restored.model_dump_json() == TRIGGER_DUMP


async def test_trigger_and_plain_drafts_still_post_and_replay(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a trigger's draft request and a member's plain one.
    request = ProposalRequest(
        title="Review shipment S1",
        action="create_task",
        expected_version=await case_version(client),
        idempotency_key="trigger-key-0001",
    )
    plain = {
        "title": "Check the manifest",
        "action": "create_task",
        "expected_version": await case_version(client),
        "idempotency_key": str(uuid4()),
        "evidence_ids": [],
    }
    # When each is submitted twice.
    database = Database(settings)
    try:
        drafted = []
        for _ in range(2):
            async with database.sessions.begin() as session:
                drafted.append(
                    await submit_proposal(
                        session,
                        user=Identity(id="local-developer"),
                        request=request,
                        origin=TRIGGER,
                    )
                )
    finally:
        await database.close()
    first = await client.post(f"{BASE}/proposals", json=plain)
    second = await client.post(f"{BASE}/proposals", json=plain)
    # Then each replays its first proposal and only the trigger's carries an origin.
    assert drafted[0].id == drafted[1].id and drafted[0].origin == TRIGGER
    assert first.status_code == second.status_code == 200, second.text
    assert first.json()["id"] == second.json()["id"] and "origin" not in first.json()
    origins = {p["id"]: p.get("origin") for p in await proposals(client)}
    assert origins == {drafted[0].id: TRIGGER.model_dump(), first.json()["id"]: None}


async def test_a_replayed_draft_must_name_the_same_answer(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a draft started from one answer, a second answer, and a plain draft.
    conversation, turn = await ask(client, settings)
    other, other_turn = await ask(client, settings)
    quote = citations(turn)["E1"]
    key, plain_key = str(uuid4()), str(uuid4())
    first = await draft(client, answer(conversation, turn["id"]), ["E1"], quote, key=key)
    plain = await draft(client, None, ["E1"], quote, key=plain_key)
    assert first.status_code == plain.status_code == 200, first.text
    # When the same keys are posted again with the same or a different origin.
    same = await draft(client, answer(conversation, turn["id"]), ["E1"], quote, key=key)
    moved = await draft(client, answer(other, other_turn["id"]), ["E1"], quote, key=key)
    dropped = await draft(client, None, ["E1"], quote, key=key)
    added = await draft(client, answer(conversation, turn["id"]), ["E1"], quote, key=plain_key)
    # Then only the identical request replays.
    assert same.status_code == 200, same.text
    assert same.json()["id"] == first.json()["id"]
    for refused in (moved, dropped, added):
        assert refused.status_code == 409, refused.text
        assert refused.json() == {"detail": "Idempotency key belongs to a different request"}
    assert len(await proposals(client)) == 2
