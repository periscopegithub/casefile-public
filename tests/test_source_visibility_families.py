"""Task 15: one test per D11 row, then the rules each family adds (plan D11, contract 4.1)."""

import json
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from join_api_support import join_decision, join_fixture
from pipeline_support import PIPELINES, pipeline_people, pipeline_preview, publish_pipeline
from qa_graph import load_qa_graph
from sqlalchemy import text
from test_approval_paths import (
    CANNOT_READ_ALL,
    HIGHER,
    ORGANIZATION,
    QUOTE,
    create_dataset,
    ok,
    propose,
    refused,
    summary_run,
    write,
)
from test_dataset_support import (
    PREFIX,
    DatasetFixture,
    approve,
    create_people,
    finish_preview,
    upload_csv,
)
from test_import_api import jade  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_summary_api_support import SummaryFixture, publish_summary, ready_summary
from trigger_support import activate_trigger, save_trigger

from harbor import org_store
from harbor.auth import Identity, require_member
from harbor.change_reader import Reader
from harbor.change_reader import sets as change_sets
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.evidence_files import write_evidence
from harbor.ids import stable_id
from harbor.ontology_contracts import ObjectRecord, PropertyAssertion, SourceReference
from harbor.ontology_writes import Cause, add_assertions, create_objects, delete_records
from harbor.run_records import workspace_with_runs
from harbor.schemas import AuditEvent, Evidence, Hypothesis, Run, ToolStep
from harbor.source_policy import ALLOW_ALL, SourcePolicy, visibility_for
from harbor.store import load_workspace, save_workspace
from harbor.summary_contracts import Summary, SummaryVersion
from harbor.trigger_engine import evaluate_triggers
from harbor.trigger_rows import TriggerFiringRow
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
Clients = Callable[[str], httpx.AsyncClient]
NOT_FOUND_PROPOSAL: Final = "Proposal not found"
ADMINS_ONLY: Final = "System admins only."
APPROVE: Final = {"decision": "approved"}
CHANGES: Final = "/api/changes?before=head&limit=100"
SPF_CAUSE: Final = Cause("local-developer", "proposal", "p-spf", source_id="seed-spf")
ICA_CAUSE: Final = Cause("local-developer", "proposal", "p-ica", source_id="seed-ica")
ROOT_CAUSE: Final = Cause("local-developer", "proposal", "p-root", source_id="T0001")
QUIET_WORDS: Final = ("Quiet Holdings", "quiet ledger words", "Ruritania", "E8")
WATCH_VALUE: Final = "SecretHW-91c2"
PANEL: Final = str(uuid4())
WATCH: Final[dict[str, Any]] = {
    "id": "nationality_watch",
    "label": "Nationality watch",
    "watch": {"kind": "base", "types": ["person"]},
    "condition": {"kind": "property_changed", "properties": ["nationality"]},
    "effect": {"action": "create_task", "title": "Recheck the nationality", "parameters": {}},
}


@pytest.fixture
async def qa(settings: Settings, org: org_fixture.Org) -> None:
    await load_qa_graph(settings)


@pytest.fixture
async def lab(settings: Settings, org: org_fixture.Org, dataset_lab: None) -> None:
    """D16 first, then the Import Lab workspace and the helper approver (Task 14 D-14)."""


async def access(settings: Settings, op: str, team_id: str, *sources: str) -> None:
    async def change(session: Any) -> None:
        apply = org_fixture.grant_source if op == "grant" else org_fixture.revoke_source
        for source in sources:
            await apply(session, team_id, source)

    await write(settings, change)


async def move(settings: Settings, kind: str, ids: Iterable[str], source: str) -> None:
    async def change(session: Any) -> None:
        await org_fixture.move_to_source(session, kind, list(ids), source)  # pyright: ignore[reportArgumentType]

    await write(settings, change)


async def same_as_unknown(
    client: httpx.AsyncClient, method: str, hidden: str, unknown: str, body: Any = None
) -> httpx.Response:
    first = await client.request(method, hidden, json=body)
    second = await client.request(method, unknown, json=body)
    assert (first.status_code, first.content) == (second.status_code, second.content), (
        hidden,
        first.text,
        second.text,
    )
    assert {k: v for k, v in first.headers.items() if k != "date"} == {
        k: v for k, v in second.headers.items() if k != "date"
    }
    return first


def ids(items: Iterable[dict[str, Any]]) -> set[str]:
    return {item["id"] for item in items}


async def workspace_of(client: httpx.AsyncClient) -> dict[str, Any]:
    return ok(await client.get("/api/workspace"))


async def queue_all(client: httpx.AsyncClient) -> set[str]:
    return ids(ok(await client.get("/api/review/queue", params={"tab": "all"}))["items"])


async def shown_to(clients: Clients, proposal_id: str, readers: Iterable[str]) -> dict[str, bool]:
    found: dict[str, bool] = {}
    for reader in readers:
        client = clients(reader)
        listed = proposal_id in ids((await workspace_of(client))["proposals"])
        queued = proposal_id in await queue_all(client)
        assert listed == queued, reader
        found[reader] = listed
    return found


async def visibility_of(settings: Settings, staff_id: str) -> Any:
    async def read(session: Any) -> Any:
        return await visibility_for(session, Identity(id=staff_id))

    return await write(settings, read)


async def add_evidence(settings: Settings, evidence_id: str, content: str, source: str) -> None:
    async def add(session: Any) -> None:
        value = Evidence(
            id=evidence_id,
            title=f"{evidence_id} record",
            kind="text",
            content=content,
            occurred_at="2026-03-01",
            data_source_id=source,
            sha256=sha256(content.encode()).hexdigest(),
        )
        value = value.model_copy(update={"file_sha256": write_evidence(settings.data_dir, value)})
        workspace = await load_workspace(session, locked=True)
        await save_workspace(
            session, workspace.model_copy(update={"evidence": [*workspace.evidence, value]})
        )

    await write(settings, add)


async def plant_audit(settings: Settings, *events: tuple[str, str, str]) -> None:
    async def add(session: Any) -> None:
        workspace = await load_workspace(session, locked=True, ontology=False)
        planted = [
            AuditEvent(
                id=str(uuid4()),
                actor=actor,
                operation=operation,
                target_id=target,
                created_at=datetime.now(UTC).isoformat(),
                outcome="success",
            )
            for actor, operation, target in events
        ]
        await save_workspace(
            session, workspace.model_copy(update={"audit": [*workspace.audit, *planted]})
        )

    await write(settings, add)


async def add_hypothesis(settings: Settings, hypothesis_id: str, source: str, *cited: str) -> None:
    async def add(session: Any) -> None:
        workspace = await load_workspace(session, locked=True, ontology=False)
        hypothesis = Hypothesis.model_validate(
            {
                "id": hypothesis_id,
                "title": f"{hypothesis_id} hypothesis",
                "statement": "Ada Lim works for Northwind Trading",
                "supporting": list(cited),
                "contradicting": [],
                "data_source_id": source,
            }
        )
        await save_workspace(
            session,
            workspace.model_copy(update={"hypotheses": [*workspace.hypotheses, hypothesis]}),
        )

    await write(settings, add)


async def evidence_turn(
    client: httpx.AsyncClient, settings: Settings, question: str
) -> tuple[str, str]:
    url = f"/api/conversations/{ok(await client.post('/api/conversations', json={}), 201)['id']}"
    body = {"question": question, "mode": "evidence_search", "request_id": str(uuid4())}
    sent = ok(await client.post(f"{url}/turns", json=body), 202)
    await run_worker(settings, once=True)
    return url, sent["id"]


async def test_d11_objects_properties_links_evidence_and_uploads_follow_the_reader_rules(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, vic, cara = client_as("ana"), client_as("vic"), client_as("cara")

    # Given the QA graph, where P1's primary nationality is SPF's and a candidate is ICA's
    # When ana reads P1
    p1 = await ana.get("/api/objects/P1")

    # Then she reads SPF's value and not ICA's
    assert p1.status_code == 200, p1.text
    assert p1.json()["object"]["properties"]["nationality"] == "Singaporean"
    assert "Indonesian" not in p1.text

    # And vic, who reads none of P2's sources, gets the answer of an unknown id
    refusal = await same_as_unknown(vic, "GET", "/api/objects/P2", f"/api/objects/{uuid4()}")
    assert refusal.json() == {"detail": "Object not found"}

    # And search finds only evidence the reader's sources hold
    found = ids(ok(await ana.get("/api/search", params={"q": "Blue Line Shipping"})))
    assert "E4" in found and "E3" not in found
    assert ok(await vic.get("/api/search", params={"q": "Blue Line Shipping"})) == []

    # And an upload in T0001's source is read by cara and answers vic like an unknown upload
    dataset_id = await create_dataset(cara)
    upload = ok(
        await cara.post(
            f"/api/datasets/{dataset_id}/uploads",
            params={"filename": "organizations.csv"},
            content=b"id,name,country\nq-1,Quiet Freight,Singapore\n",
            headers={"Content-Type": "text/csv"},
        ),
        201,
    )
    source = f"/api/datasets/{dataset_id}/uploads/{upload['id']}/source"
    assert (await cara.get(source)).status_code == 200
    await same_as_unknown(
        vic, "GET", source, f"/api/datasets/{dataset_id}/uploads/{uuid4()}/source"
    )


async def test_d11_proposals_show_to_the_proposer_eligible_approvers_and_readers_of_the_team_and_records(  # noqa: E501  # the D11 row's name
    settings: Settings, client_as: Clients, qa: None
) -> None:
    everyone = ("ana", "ben", "cara", "gil", "hal", "vic")

    # Given (a) ana's proposal citing E1 from seed-spf
    anas = await propose(client_as("ana"), evidence_ids=["E1"], quote=QUOTE)

    # Then the proposer and her eligible approvers see it, and vic doesn't
    assert await shown_to(client_as, anas["id"], everyone) == {
        "ana": True,
        "ben": True,
        "cara": True,
        "gil": True,
        "hal": True,
        "vic": False,
    }

    # Given (b) ben's proposal citing E4, moved to his Team's source T0002
    await move(settings, "evidence", ["E4"], "T0002")
    bens = await propose(
        client_as("ben"), evidence_ids=["E4"], quote="signed a partnership", title="Check E4"
    )

    # Then his eligible approvers see it, and ana and vic, neither eligible nor readers, don't
    assert await shown_to(client_as, bens["id"], everyone) == {
        "ana": False,
        "ben": True,
        "cara": True,
        "gil": True,
        "hal": True,
        "vic": False,
    }

    # Given (c) T0004 reads T0002, and ben proposes a new organization citing E4
    await access(settings, "grant", "T0004", "T0002")
    created = await propose(
        client_as("ben"),
        "create_object",
        parameters=ORGANIZATION,
        evidence_ids=["E4"],
        quote="signed a partnership",
    )
    vic = client_as("vic")
    assert isinstance(await visibility_of(settings, "vic"), SourcePolicy)

    # Then vic, who is not eligible for ben, reads it whole as a reader of T0002 and E4
    [hers] = [p for p in (await workspace_of(vic))["proposals"] if p["id"] == created["id"]]
    [caras] = [
        p for p in (await workspace_of(client_as("cara")))["proposals"] if p["id"] == created["id"]
    ]
    assert hers == caras
    assert created["id"] in await queue_all(vic)

    # And when T0004 no longer reads T0002 she doesn't, and its review answers like an unknown id
    await access(settings, "revoke", "T0004", "T0002")
    assert created["id"] not in ids((await workspace_of(vic))["proposals"])
    assert created["id"] not in await queue_all(vic)
    await same_as_unknown(
        vic,
        "POST",
        f"/api/proposals/{created['id']}/review",
        f"/api/proposals/{uuid4()}/review",
        APPROVE,
    )

    # When (d) vic reviews ana's proposal, and ben reviews cara's, each beside a random id
    for_vic = await same_as_unknown(
        vic,
        "POST",
        f"/api/proposals/{anas['id']}/review",
        f"/api/proposals/{uuid4()}/review",
        APPROVE,
    )
    caras_task = await propose(client_as("cara"), title="Check the head office manifest")
    for_ben = await same_as_unknown(
        client_as("ben"),
        "POST",
        f"/api/proposals/{caras_task['id']}/review",
        f"/api/proposals/{uuid4()}/review",
        APPROVE,
    )

    # Then vic hears why she can't approve, and ben gets the not-found of an unknown id
    refused(for_vic, 403, HIGHER)
    refused(for_ben, 404, NOT_FOUND_PROPOSAL)

    # When (e) E1 moves to a source T0006 doesn't read, and hal approves ana's proposal
    intel = await write(
        settings,
        lambda session: org_fixture.register_source(
            session, "Intel only", readers=("T0001", "T0003")
        ),
    )
    await move(settings, "evidence", ["E1"], intel)

    # Then the read rule still refuses him, though he still sees it
    refused(
        await client_as("hal").post(f"/api/proposals/{anas['id']}/review", json=APPROVE),
        403,
        CANNOT_READ_ALL,
    )
    assert (await shown_to(client_as, anas["id"], ["hal"])) == {"hal": True}


async def quiet_holdings(settings: Settings) -> None:
    """Q1, named, described and valued in T0001, with a seed-spf country candidate citing E1."""
    await add_evidence(settings, "E8", "Quiet Holdings moved to Freedonia.", "T0001")

    async def plant(session: Any) -> None:
        workspace = await load_workspace(session, ontology=False)
        e1 = next(e for e in workspace.evidence if e.id == "E1")
        await create_objects(
            session,
            [
                ObjectRecord(
                    id="Q1",
                    type_id="organization",
                    name="Quiet Holdings",
                    description="quiet ledger words",
                    properties={"country": "Ruritania"},
                )
            ],
            ROOT_CAUSE,
        )
        await add_assertions(
            session,
            [
                PropertyAssertion(
                    id="cand-spf-1",
                    object_id="Q1",
                    property_name="country",
                    value="Freedonia",
                    source=SourceReference(
                        evidence_id="E1",
                        version=e1.version,
                        sha256=e1.sha256,
                        locator=e1.locator,
                        quote="Northwind Trading",
                    ),
                    data_source_id="seed-spf",
                    source_date=date(2025, 1, 1),
                )
            ],
            SPF_CAUSE,
        )
        # A later T0001 value keeps Ruritania primary over the SPF candidate
        await add_assertions(
            session,
            [
                PropertyAssertion(
                    id="root-country-1",
                    object_id="Q1",
                    property_name="country",
                    value="Ruritania",
                    data_source_id="T0001",
                    source_date=date(2026, 1, 1),
                )
            ],
            ROOT_CAUSE,
        )

    await write(settings, plant)


async def test_d11_an_eligible_approver_who_cannot_read_the_records_sees_only_the_proposed_values(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    # Given Q1, whose name, description and country are T0001's, and two proposals ana made while
    # T0003 read T0001: to show Q1's SPF country candidate instead (citing E1), and a task citing
    # E8 (T0001) and E1
    await quiet_holdings(settings)
    await access(settings, "grant", "T0003", "T0001")
    ana = client_as("ana")
    current = ok(await ana.get("/api/objects/Q1"))
    selection = ok(
        await ana.post(
            "/api/proposals",
            json={
                "action": "select_property_value",
                "title": "Show the reviewed country",
                "target_id": "Q1",
                "expected_version": (await workspace_of(ana))["meta"]["version"],
                "evidence_ids": ["E1"],
                "idempotency_key": str(uuid4()),
                "property_selection": {
                    "assertion_id": "cand-spf-1",
                    "expected_object_version": current["object"]["version"],
                    "reason": "Prefer the reviewed record",
                },
            },
        )
    )
    task = await propose(
        ana, title="Check the move", evidence_ids=["E8", "E1"], quote="moved to Freedonia"
    )
    await access(settings, "revoke", "T0003", "T0001")
    ben = client_as("ben")

    # When ben, eligible for ana's Team but no reader of T0001, reads the workspace and queue
    assert isinstance(await visibility_of(settings, "ben"), SourcePolicy)
    listed = await ben.get("/api/workspace")
    queued = await ben.get("/api/review/queue", params={"tab": "all"})

    # Then he finds the selection with the proposed value only
    shown = {p["id"]: p for p in listed.json()["proposals"]}
    assert {selection["id"], task["id"]} <= ids(queued.json()["items"])
    seen = shown[selection["id"]]
    change = seen["property_change"]
    assert (change["object_name"], change.get("object_description", "")) == ("", "")
    assert change["previous"]["present"] is False
    assert [k for k, v in change.items() if k.endswith("_source_id") and v == "T0001"] == []
    assert seen["evidence_ids"] == ["E1"]
    assert (seen.get("citation") or {"evidence_id": "E1"})["evidence_id"] == "E1"
    assert seen["target_id"] == ""
    assert change["assertion"]["value"] == "Freedonia"

    # And the task without E8 or its quote
    assert shown[task["id"]]["evidence_ids"] == ["E1"]
    assert shown[task["id"]].get("citation") is None
    for body in (listed.text, queued.text):
        assert [word for word in (*QUIET_WORDS, "moved to Freedonia") if word in body] == []

    # And his approve is refused by the read rule
    for proposal in (selection, task):
        refused(
            await ben.post(f"/api/proposals/{proposal['id']}/review", json=APPROVE),
            403,
            CANNOT_READ_ALL,
        )

    # And cara, a reader of every source, sees the stored proposals unchanged
    async def stored(session: Any) -> dict[str, Any]:
        workspace = await load_workspace(session, ontology=False)
        return {p.id: p.model_dump(mode="json") for p in workspace.proposals}

    held = await write(settings, stored)
    caras = {p["id"]: p for p in (await workspace_of(client_as("cara")))["proposals"]}
    for proposal in (selection, task):
        assert caras[proposal["id"]] == held[proposal["id"]]


async def test_a_replayed_proposal_answers_what_the_proposers_listings_show(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    # Given vic's task on P1 citing E1, proposed while T0004 read seed-spf
    await access(settings, "grant", "T0004", "seed-spf")
    vic = client_as("vic")
    body = {
        "title": "Check Ada",
        "action": "create_task",
        "target_id": "P1",
        "evidence_ids": ["E1"],
        "quote": QUOTE,
        "expected_version": (await workspace_of(vic))["meta"]["version"],
        "idempotency_key": str(uuid4()),
    }
    first = ok(await vic.post("/api/proposals", json=body))
    assert (first["target_id"], first["evidence_ids"]) == ("P1", ["E1"])

    # When T0004 no longer reads seed-spf and vic replays the same request
    await access(settings, "revoke", "T0004", "seed-spf")
    replay = await vic.post("/api/proposals", json=body)

    # Then the replay answers exactly her workspace entry: the proposed values only
    [listed] = [p for p in (await workspace_of(vic))["proposals"] if p["id"] == first["id"]]
    assert ok(replay) == listed
    assert (listed["target_id"], listed["evidence_ids"]) == ("", [])
    assert [word for word in ("P1", "E1", QUOTE) if word in replay.text] == []


async def test_a_selected_candidate_from_a_source_the_reader_cannot_read_is_not_shown(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    # Given a nationality candidate on P1 from a source only T0001 and T0003 read, and ana's
    # proposal to show it
    async def plant(session: Any) -> str:
        source = await org_fixture.register_source(
            session, "Harbour watch", readers=("T0001", "T0003")
        )
        await add_assertions(
            session,
            [
                PropertyAssertion(
                    id="cand-watch-1",
                    object_id="P1",
                    property_name="nationality",
                    value=WATCH_VALUE,
                    data_source_id=source,
                    source_date=date(2026, 1, 1),
                )
            ],
            Cause("local-developer", "proposal", "p-watch", source_id=source),
        )
        return source

    source = await write(settings, plant)
    ana, ben, cara = client_as("ana"), client_as("ben"), client_as("cara")
    current = ok(await ana.get("/api/objects/P1"))
    selection = ok(
        await ana.post(
            "/api/proposals",
            json={
                "action": "select_property_value",
                "title": "Show the watch nationality",
                "target_id": "P1",
                "expected_version": (await workspace_of(ana))["meta"]["version"],
                "evidence_ids": [],
                "idempotency_key": str(uuid4()),
                "property_selection": {
                    "assertion_id": "cand-watch-1",
                    "expected_object_version": current["object"]["version"],
                    "reason": "Prefer the watch record",
                },
            },
        )
    )

    # When ben, eligible for ana's Team but no reader of that source, lists the proposal
    bodies = [
        await ben.get("/api/workspace"),
        await ben.get("/api/review/queue", params={"tab": "all"}),
        await ben.get("/api/action-types/select_property_value/log"),
    ]

    # Then every listing holds the proposal, but not the candidate's value, id or source
    for body in bodies:
        assert body.status_code == 200, body.text
        assert selection["id"] in body.text
        assert [w for w in (WATCH_VALUE, "cand-watch-1", source) if w in body.text] == []
    [seen] = [p for p in bodies[0].json()["proposals"] if p["id"] == selection["id"]]
    assert seen.get("property_selection") is None
    assert seen["property_change"]["assertion"]["value"] is None
    refused(
        await ben.post(f"/api/proposals/{selection['id']}/review", json=APPROVE),
        403,
        CANNOT_READ_ALL,
    )

    # And cara, a reader of the source, sees the candidate
    assert WATCH_VALUE in (await cara.get("/api/workspace")).text

    # And once ana's Team loses the source, her own proposal no longer shows its value
    await access(settings, "revoke", "T0003", source)
    for body in (
        await ana.get("/api/workspace"),
        await ana.get("/api/action-types/select_property_value/log"),
    ):
        assert selection["id"] in body.text
        assert [w for w in (WATCH_VALUE, "cand-watch-1", source) if w in body.text] == []


async def test_an_objects_property_decisions_follow_the_proposals_row(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    # Given an SPF nationality candidate on P1, and ana's proposal to show it
    async def plant(session: Any) -> None:
        await add_assertions(
            session,
            [
                PropertyAssertion(
                    id="cand-spf-nat",
                    object_id="P1",
                    property_name="nationality",
                    value="Malaysian",
                    data_source_id="seed-spf",
                    source_date=date(2024, 1, 1),
                )
            ],
            SPF_CAUSE,
        )

    await write(settings, plant)
    ana, vic, cara = client_as("ana"), client_as("vic"), client_as("cara")
    current = ok(await ana.get("/api/objects/P1"))
    selection = ok(
        await ana.post(
            "/api/proposals",
            json={
                "action": "select_property_value",
                "title": "Show the SPF nationality",
                "target_id": "P1",
                "expected_version": (await workspace_of(ana))["meta"]["version"],
                "evidence_ids": [],
                "idempotency_key": str(uuid4()),
                "property_selection": {
                    "assertion_id": "cand-spf-nat",
                    "expected_object_version": current["object"]["version"],
                    "reason": "Prefer the SPF record",
                },
            },
        )
    )

    # And vic's Team reads every registered source except ana's Team source T0003
    async def every_source(session: Any) -> list[str]:
        return [source.id for source in await org_store.list_sources(session)]

    await access(
        settings,
        "grant",
        "T0004",
        *[s for s in await write(settings, every_source) if s not in {"T0003", "T0004"}],
    )
    assert isinstance(await visibility_of(settings, "vic"), SourcePolicy)

    # When vic, neither eligible for ana's Team nor a reader of it, lists proposals and opens P1
    detail = await vic.get("/api/objects/P1")

    # Then the proposal is in none of them, and P1's detail names neither it nor its proposer
    assert selection["id"] not in ids((await workspace_of(vic))["proposals"])
    assert selection["id"] not in await queue_all(vic)
    assert ok(detail)["property_decisions"] == []
    assert selection["id"] not in detail.text

    # And ana and cara still find the pending decision on P1
    for reader in (ana, cara):
        decisions = ok(await reader.get("/api/objects/P1"))["property_decisions"]
        assert [(d["proposal_id"], d["proposed_by"]) for d in decisions] == [
            (selection["id"], "ana")
        ]


async def test_d11_tasks_notes_and_hypotheses_follow_their_authors_team_and_drop_unreadable_citations(  # noqa: E501  # the D11 row's name
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ben, cara, vic, ana = client_as("ben"), client_as("cara"), client_as("vic"), client_as("ana")

    # Given ben's note, which a client can't stamp with a source
    note = ok(await ben.post("/api/notes", json={"body": "Check the T0002 manifests"}))
    stamped = await ben.post("/api/notes", json={"body": "Mine", "data_source_id": "seed-spf"})
    assert stamped.status_code == 422, stamped.text

    # And ben's approved task, and a seed-spf hypothesis citing E1 and E3 (ICA)
    task = await propose(ben, title="Check the bank records")
    ok(await cara.post(f"/api/proposals/{task['id']}/review", json=APPROVE))
    await add_hypothesis(settings, "H-spf", "seed-spf", "E1", "E3")

    # Then the note and the task carry ben's Team source
    assert note["data_source_id"] == "T0002"
    caras = await workspace_of(cara)
    [stored_task] = [t for t in caras["tasks"] if t["id"] == task["id"]]
    assert stored_task["data_source_id"] == "T0002"
    assert note["id"] in ids(caras["notes"])

    # And ana reads the hypothesis without E3, with no count or placeholder for it
    [hypothesis] = [h for h in (await workspace_of(ana))["hypotheses"] if h["id"] == "H-spf"]
    assert hypothesis["supporting"] == ["E1"]
    assert [k for k in hypothesis if k.startswith("restricted")] == []
    assert note["id"] not in ids((await workspace_of(ana))["notes"])

    # And vic, who reads neither T0002 nor seed-spf, has none of them
    vics = await workspace_of(vic)
    assert note["id"] not in ids(vics["notes"])
    assert task["id"] not in ids(vics["tasks"])
    assert "H-spf" not in ids(vics["hypotheses"])


async def audit_targets(client: httpx.AsyncClient) -> set[str]:
    return {event["target_id"] for event in (await workspace_of(client))["audit"]}


async def test_d11_audit_events_show_only_while_their_target_is_visible(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, ben, cara, vic, gil = (client_as(s) for s in ("ana", "ben", "cara", "vic", "gil"))

    # Given ben's note, ana's proposal, ana's conversation and chat job, and planted events on a
    # hidden object, a type label and ana's chat job
    note = ok(await ben.post("/api/notes", json={"body": "Check the manifests"}))
    proposal = await propose(ana, evidence_ids=["E1"], quote=QUOTE)
    url, chat_job = await evidence_turn(ana, settings, "Who works for Northwind Trading?")
    conversation_id = url.rsplit("/", 1)[1]
    await plant_audit(
        settings,
        ("local-developer", "object.flagged", "O2"),
        ("local-developer", "type.changed", "organization"),
        ("ana", "personal_chat.completed", chat_job),
        ("ana", "ai.turn_stopped", chat_job),
    )

    # And gil's dashboard, saved twice, and a summary preview over cara's T0001 upload
    created = ok(
        await gil.post(
            "/api/dashboards",
            json={"title": "Compliance board", "panels": [], "request_id": str(uuid4())},
        ),
        201,
    )
    dashboard_id = created["dashboard_id"]
    ok(
        await gil.post(
            f"/api/dashboards/{dashboard_id}/versions",
            json={
                "title": "Compliance board v2",
                "panels": [],
                "request_id": str(uuid4()),
                "expected_version": 1,
            },
        ),
        201,
    )
    _, run = await summary_run(client_as, settings, "cara")
    await plant_audit(settings, ("cara", "job.cancelled", run["job_id"]))

    # When each reader reads the workspace audit
    seen = {reader: await audit_targets(client_as(reader)) for reader in ("ana", "cara", "vic")}

    # Then the note's and proposal's events follow their targets
    assert (note["id"] in seen["cara"], note["id"] in seen["vic"]) == (True, False)
    assert (proposal["id"] in seen["ana"], proposal["id"] in seen["vic"]) == (True, False)

    # And the hidden object's event shows only to its readers; the type label's to everyone
    assert ("O2" in seen["cara"], "O2" in seen["ana"], "O2" in seen["vic"]) == (True, False, False)
    assert all("organization" in targets for targets in seen.values())

    # And dashboard events follow the dashboard, by the id before the version
    versioned = {t for t in seen["cara"] if t.startswith(f"{dashboard_id}:")}
    assert versioned == {f"{dashboard_id}:1", f"{dashboard_id}:2"}
    assert {t for t in seen["vic"] if t.startswith(dashboard_id)} == set()

    # And the conversation and its chat job are ana's alone, whoever else reads
    assert {conversation_id, chat_job} <= seen["ana"]
    assert {conversation_id, chat_job} & (seen["cara"] | seen["vic"]) == set()

    # And the summary preview job's events follow the run's inputs
    assert run["job_id"] in seen["cara"]
    assert run["job_id"] not in seen["vic"]


async def test_d11_merges_show_only_while_both_objects_are_visible(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    # Given an approved merge of P3 into P1
    cara = client_as("cara")
    merge = await propose(
        client_as("ana"),
        "merge_entities",
        title="Same person",
        parameters={"target": "P1", "other": "P3"},
    )
    ok(await cara.post(f"/api/proposals/{merge['id']}/review", json=APPROVE))

    # When cara and vic read the workspace
    # Then cara sees the merge, and vic, who sees neither object, sees none
    vic = client_as("vic")
    assert (await workspace_of(cara))["merges"] == {"P3": "P1"}
    assert (await workspace_of(vic))["merges"] == {}

    # Given vic's Team reads seed-spf, so she sees P1 and not P3
    await access(settings, "grant", "T0004", "seed-spf")
    assert (await vic.get("/api/objects/P1")).status_code == 200
    assert (await vic.get("/api/objects/P3")).status_code == 404

    # Then one visible object is not enough: she still sees no merge
    assert (await workspace_of(vic))["merges"] == {}

    # And once her Team also reads P3's source she sees the merge
    await access(settings, "grant", "T0004", "seed-cnb-surveillance")
    assert (await vic.get("/api/objects/P3")).status_code == 200
    assert (await workspace_of(vic))["merges"] == {"P3": "P1"}


async def account_versions(settings: Settings) -> None:
    """A9 (SPF name and number) gains ICA banks, then an SPF number; A8 is ICA-named."""

    async def plant(session: Any) -> None:
        records = [
            ObjectRecord(
                id=object_id,
                type_id="account",
                name=name,
                properties={"number": number, "bank": "Harbour Bank"},
            )
            for object_id, name, number in (
                ("A9", "Account 009", "009"),
                ("A8", "Account 008", "008"),
            )
        ]
        await create_objects(session, records[:1], SPF_CAUSE)
        await create_objects(session, records[1:], ICA_CAUSE)

    await write(settings, plant)
    for value, source, day in (
        ("Lion Bank", "seed-ica", date(2026, 6, 1)),
        ("Tiger Bank", "seed-ica", date(2026, 7, 1)),
    ):
        await candidate(settings, "A9", "bank", value, source, day)
    await candidate(settings, "A9", "number", "010", "seed-spf", date(2026, 8, 1))
    await candidate(settings, "A8", "number", "011", "seed-spf", date(2026, 8, 1))


async def candidate(
    settings: Settings, object_id: str, name: str, value: str, source: str, day: date
) -> None:
    async def add(session: Any) -> None:
        await add_assertions(
            session,
            [
                PropertyAssertion(
                    id=f"{object_id}-{name}-{value}",
                    object_id=object_id,
                    property_name=name,
                    value=value,
                    data_source_id=source,
                    source_date=day,
                )
            ],
            Cause("local-developer", "proposal", f"p-{uuid4()}", source_id=source),
        )

    await write(settings, add)


def object_versions(history: list[dict[str, Any]], object_id: str) -> list[dict[str, Any]]:
    """The object's own entries, oldest first (the route lists newest first; a deletion keeps
    the version number of the version it ends)."""
    return [v for v in reversed(history) if (v["kind"], v["record_id"]) == ("object", object_id)]


async def test_d11_history_and_violations_filter_each_value_of_a_visible_record(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, cara = client_as("ana"), client_as("cara")

    # Given A9, created by SPF, whose bank then twice becomes ICA's, then whose number becomes a
    # newer SPF value; and A8, named by ICA, with a newer SPF number
    await account_versions(settings)
    held = object_versions(ok(await cara.get("/api/objects/A9/history")), "A9")
    assert [v["version"] for v in held] == [1, 2, 3, 4]

    # When ana reads A9's history
    seen = object_versions(ok(await ana.get("/api/objects/A9/history")), "A9")

    # Then she reads the versions in which a value she reads changed, each without ICA's values
    assert [v["version"] for v in seen] == [1, 2, 4]
    for version in seen[1:]:
        assert "bank" not in version["payload"]["properties"]
        assert "seed-ica" not in json.dumps(version["payload"])
    assert seen[-1]["payload"]["properties"]["number"] == "010"

    # And A8's history answers her like an unknown id, as A8 itself does
    await same_as_unknown(ana, "GET", "/api/objects/A8/history", f"/api/objects/{uuid4()}/history")
    await same_as_unknown(ana, "GET", "/api/objects/A8", f"/api/objects/{uuid4()}")

    # When A9 (last named by SPF, last banked by ICA) and A8 are deleted
    async def delete(session: Any) -> None:
        await delete_records(session, "object", ["A9", "A8"], Cause("test", "setup", "gone"))

    await write(settings, delete)

    # Then A9's history still answers ana, ending in its deletion, and A8's like an unknown id
    gone = object_versions(ok(await ana.get("/api/objects/A9/history")), "A9")
    assert [v["operation"] for v in gone][-1] == "deleted"
    assert [v["version"] for v in gone][:-1] == [1, 2, 4]
    await same_as_unknown(ana, "GET", "/api/objects/A8/history", f"/api/objects/{uuid4()}/history")

    # Given a violation on P1's ICA candidate made primary
    await candidate(settings, "P1", "nationality", "Thai", "seed-ica", date(2026, 9, 1))
    database = Database(settings)
    try:
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO ontology_violations (record_kind, record_id, property, rule, "
                    "detail) VALUES ('object', 'P1', 'nationality', 'kind', CAST(:detail AS jsonb))"
                ),
                {"detail": json.dumps({"message": "Nationality must be text"})},
            )
    finally:
        await database.close()

    # Then cara sees the violation and ana doesn't
    assert ok(await ana.get("/api/objects/P1"))["violations"] == []
    assert len(ok(await cara.get("/api/objects/P1"))["violations"]) == 1


def feed_records(page: dict[str, Any]) -> set[str]:
    return {r["id"] for entry in page["entries"] for r in entry["records"]}


async def feed(client: httpx.AsyncClient) -> dict[str, Any]:
    return ok(await client.get(CHANGES))


async def test_d11_the_change_feed_skips_entries_the_rows_above_hide(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, ben, cara, vic = (client_as(s) for s in ("ana", "ben", "cara", "vic"))
    before = {reader: await feed(client_as(reader)) for reader in ("ana", "vic")}

    # Given ben's note, ana's note, ana's proposal and an ICA nationality candidate on P1
    ok(await ben.post("/api/notes", json={"body": "Ben's manifests"}))
    anas_note = ok(await ana.post("/api/notes", json={"body": "Ana's manifests"}))
    proposal = await propose(ana, evidence_ids=["E1"], quote=QUOTE)
    await candidate(settings, "P1", "nationality", "Thai", "seed-ica", date(2025, 1, 1))

    # When each reads the feed
    pages = {reader: await feed(client_as(reader)) for reader in ("ana", "cara", "vic")}

    # Then cara reads every entry, and vic reads none of them
    cara_actors = [(e["actor"], e["cause"]["id"]) for e in pages["cara"]["entries"]]
    assert ("ben", "note.created") in cara_actors and ("ana", "note.created") in cara_actors
    assert proposal["id"] in {p for e in pages["cara"]["entries"] for p in e["proposals"]}
    assert "P1-nationality-Thai" in feed_records(pages["cara"])
    assert pages["vic"]["entries"] == before["vic"]["entries"]

    # And ana reads her own note's entry, not ben's, and no entry for the ICA candidate
    ana_actors = [(e["actor"], e["cause"]["id"]) for e in pages["ana"]["entries"]]
    assert ("ana", "note.created") in ana_actors
    assert ("ben", "note.created") not in ana_actors
    assert "P1-nationality-Thai" not in feed_records(pages["ana"])
    added = pages["ana"]["entries"][: len(pages["ana"]["entries"]) - len(before["ana"]["entries"])]
    assert [e for e in added if e["topics"] == ["records"]] == []
    assert anas_note["id"]

    # Given A9's ICA-only bank change and A8 (ICA-named) changed by SPF
    await account_versions(settings)
    held = await feed(cara)
    assert {"A9", "A8"} <= feed_records(held)

    # Then ana's feed lists A9's readable versions only, and nothing of A8
    page = await feed(ana)
    assert "A8" not in json.dumps(page)
    a9 = [e for e in page["entries"] if "A9" in {r["id"] for r in e["records"]}]
    assert len(a9) == 3

    # And an action type save shows to vic as an actions entry
    saved = await save_trigger(ana, WATCH, "watch-v1")
    assert saved.status_code == 201, saved.text
    ok(
        await ana.post(
            "/api/action-types/check_file/versions",
            json={
                "request_id": str(uuid4()),
                "definition": {
                    "id": "check_file",
                    "label": "Check the file",
                    "edits": [{"op": "create_task", "title": "Check the file"}],
                },
            },
        ),
        201,
    )
    assert ["actions"] in [e["topics"] for e in (await feed(vic))["entries"]]


async def feed_entries(settings: Settings, staff_id: str, visibility: Any) -> list[dict[str, Any]]:
    async def read(session: Any) -> list[dict[str, Any]]:
        member = await require_member(session, Identity(id=staff_id))
        view = Reader(session=session, user_id=staff_id, visibility=visibility, member=member)
        entries = [await view.entry(row) for row in await change_sets(session, after=0)]
        return [e.model_dump(mode="json") for e in entries if e is not None]

    return await write(settings, read)


async def test_a_reader_of_every_source_reads_the_feed_a_full_reader_reads(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    # Given notes, a hypothesis, a proposal and a merge of P3 into P1 after the QA load
    ok(await client_as("ben").post("/api/notes", json={"body": "Ben's manifests"}))
    await add_hypothesis(settings, "H-feed", "seed-spf", "E1")
    await propose(client_as("ana"), evidence_ids=["E1"], quote=QUOTE)

    async def merge(session: Any) -> None:
        workspace = await load_workspace(session, locked=True, ontology=False)
        await save_workspace(session, workspace.model_copy(update={"merges": {"P3": "P1"}}))

    await write(settings, merge)

    async def every_source(session: Any) -> frozenset[str]:
        return frozenset(source.id for source in await org_store.list_sources(session))

    # When cara's feed is read as a full reader and as a reader of every registered source
    full = await feed_entries(settings, "cara", ALLOW_ALL)
    policy = await feed_entries(settings, "cara", SourcePolicy(await write(settings, every_source)))

    # Then both read the same entries, the merge included
    assert policy == full
    assert full[-1]["topics"] == ["workspace"]

    # And vic, who reads neither P1 nor P3, does not read the merge
    vic = await feed_entries(settings, "vic", await visibility_of(settings, "vic"))
    assert full[-1] not in vic


async def test_d11_shared_dashboards_follow_the_authors_team_and_resolve_panels_per_reader(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    gil, cara, vic = client_as("gil"), client_as("cara"), client_as("vic")
    unknown = str(uuid4())

    # Given gil's dashboard (T0005)
    gils = ok(
        await gil.post(
            "/api/dashboards",
            json={"title": "Compliance board", "panels": [], "request_id": str(uuid4())},
        ),
        201,
    )["dashboard_id"]

    # Then vic's catalog leaves it out, and every dashboard route answers her like an unknown id
    assert gils not in ids(ok(await vic.get("/api/dashboards")))
    for suffix in ("", "/versions", "/versions/1", "/versions/1/panels/p1"):
        await same_as_unknown(
            vic, "GET", f"/api/dashboards/{gils}{suffix}", f"/api/dashboards/{unknown}{suffix}"
        )
    save = {
        "title": "Taken over",
        "panels": [],
        "request_id": str(uuid4()),
        "expected_version": 1,
    }
    await same_as_unknown(
        vic, "POST", f"/api/dashboards/{gils}/versions", f"/api/dashboards/{unknown}/versions", save
    )

    # Given cara's dashboard with a graph panel of P1 and P2, and vic's Team reading T0001 and
    # seed-spf, so she sees P1 and not P2
    await access(settings, "grant", "T0004", "T0001", "seed-spf")
    panel_id = str(uuid4())
    panel = {
        "id": panel_id,
        "title": "Ada and Ben",
        "kind": "graph_link",
        "state": {"nodes": [{"id": "P1", "x": 0, "y": 0}, {"id": "P2", "x": 1, "y": 1}]},
    }
    caras = ok(
        await cara.post(
            "/api/dashboards",
            json={"title": "People", "panels": [panel], "request_id": str(uuid4())},
        ),
        201,
    )["dashboard_id"]

    # And cara's dashboard of P2 alone, which vic can't see
    alone = {**panel, "id": str(uuid4()), "state": {"nodes": [{"id": "P2", "x": 0, "y": 0}]}}
    only_p2 = ok(
        await cara.post(
            "/api/dashboards",
            json={"title": "Ben", "panels": [alone], "request_id": str(uuid4())},
        ),
        201,
    )["dashboard_id"]

    # Then for vic that panel is absent with no placeholder (D-56), and answers as an unknown panel
    shown = await vic.get(f"/api/dashboards/{only_p2}")
    assert ok(shown)["panels"] == [] and "unavailable" not in shown.text.lower()
    await same_as_unknown(
        vic,
        "GET",
        f"/api/dashboards/{only_p2}/versions/1/panels/{alone['id']}",
        f"/api/dashboards/{only_p2}/versions/1/panels/{uuid4()}",
    )

    # When vic resolves the panel of P1 and P2
    resolved = await vic.get(f"/api/dashboards/{caras}/versions/1/panels/{panel_id}")

    # Then she gets only the node she sees, with no hint of the other
    assert resolved.status_code == 200, resolved.text
    body = resolved.json()
    assert body["status"] == "available"
    assert "message" not in body or body["message"] is None
    assert "unavailable_node_ids" not in body
    assert [node["id"] for node in body["graph"]["nodes"]] == ["P1"]
    assert "P2" not in resolved.text

    # And saving a panel naming P2 answers her as naming an id that doesn't exist
    def naming(node: str) -> dict[str, Any]:
        state = {"nodes": [{"id": node, "x": 0, "y": 0}]}
        return {
            "title": "Mine",
            "panels": [{**panel, "state": state}],
            "request_id": str(uuid4()),
        }

    hidden = await vic.post("/api/dashboards", json=naming("P2"))
    missing = await vic.post("/api/dashboards", json=naming("no-such-id"))
    assert (hidden.status_code, hidden.content) == (422, missing.content)


async def two_revision_summary(
    client: httpx.AsyncClient, settings: Settings
) -> tuple[Any, Any, Any]:
    people = await create_people(client, b"id,name,country\nc1,Ada,GB\nc2,Bea,US\n")
    first = await approve(client, await finish_preview(client, settings, people))
    later = await upload_csv(client, people.dataset, b"id,name,country\nc1,Ada,GB\nc2,Bea,FR\n")
    second = await approve(
        client,
        await finish_preview(
            client, settings, DatasetFixture(people.dataset, people.mapping, later)
        ),
    )
    summary = Summary.model_validate(
        ok(
            await client.post(
                "/api/summaries", json={"name": "Country counts", "request_id": str(uuid4())}
            ),
            201,
        )
    )
    version = SummaryVersion.model_validate(
        ok(
            await client.post(
                f"/api/summaries/{summary.id}/versions",
                json={
                    "dataset_id": people.dataset.id,
                    "group_by": ["country"],
                    "measures": [{"op": "count", "name": "Rows"}],
                    "request_id": str(uuid4()),
                },
            ),
            201,
        )
    )
    run = await publish_summary(
        client, await ready_summary(client, settings, SummaryFixture(summary, version, second))
    )
    return first, second, run


async def run_routes(client: httpx.AsyncClient, run: Any) -> tuple[bool, list[httpx.Response]]:
    base = f"/api/summaries/{run.summary_id}/runs"
    listed = run.id in ids(ok(await client.get(base)))
    pairs = (
        [
            await same_as_unknown(
                client, "GET", f"{base}/{run.id}{suffix}", f"{base}/{uuid4()}{suffix}"
            )
            for suffix in ("", "/groups/0/contributions")
        ]
        if not listed
        else []
    )
    return listed, pairs


async def test_d11_summary_runs_need_every_input_source(
    settings: Settings, client_as: Clients, lab: None
) -> None:
    developer, vic, ben = client_as("local-developer"), client_as("vic"), client_as("ben")

    # Given a published run over the second of two approved revisions of local-developer's
    # upload (T0001), in which row c1 was unchanged, and a dashboard panel over the run
    first, _, run = await two_revision_summary(developer, settings)
    panel = {
        "id": PANEL,
        "title": "Counts",
        "kind": "summary_table",
        "summary_id": run.summary_id,
        "run_id": run.id,
    }
    board = ok(
        await developer.post(
            "/api/dashboards",
            json={"title": "Counts", "panels": [panel], "request_id": str(uuid4())},
        ),
        201,
    )["dashboard_id"]
    await access(settings, "grant", "T0004", "T0001")

    # Then vic, who reads T0001, reads the run; ben, who doesn't, gets unknown answers
    assert (await run_routes(vic, run))[0] is True
    assert (await run_routes(ben, run))[0] is False

    # When the evidence of c1, written by the first revision, moves to a source vic doesn't read
    await move(settings, "evidence", [stable_id(first.id, "c1", "source")], "seed-ica")

    # Then the run is hidden from vic, and its panel is absent for her (D-56): the dashboard
    # lists no panel, with no run id, summary id or placeholder, and the panel answers as an
    # unknown panel
    listed, answers = await run_routes(vic, run)
    assert listed is False and [r.status_code for r in answers] == [404, 404]
    for suffix in ("", "/versions/1"):
        shown = await vic.get(f"/api/dashboards/{board}{suffix}")
        assert ok(shown)["panels"] == []
        assert run.id not in shown.text and run.summary_id not in shown.text
        assert "unavailable" not in shown.text.lower()
    assert [v["panels"] for v in ok(await vic.get(f"/api/dashboards/{board}/versions"))] == [[]]
    await same_as_unknown(
        vic,
        "GET",
        f"/api/dashboards/{board}/versions/1/panels/{PANEL}",
        f"/api/dashboards/{board}/versions/1/panels/{uuid4()}",
    )
    assert [p["run_id"] for p in ok(await developer.get(f"/api/dashboards/{board}"))["panels"]] == [
        run.id
    ]

    # Given a published run over a join whose reference row's evidence then moves
    reference = await publish_pipeline(
        developer, await pipeline_preview(developer, settings, await pipeline_people(developer))
    )
    joined = await pipeline_preview(developer, settings, await join_fixture(developer, reference))
    ok(
        await developer.post(
            f"{PREFIX}/{joined.dataset_id}/revisions/{joined.id}/approve",
            json=join_decision(joined).model_dump(mode="json"),
            headers=org_fixture.APPROVER_HEADERS,
        )
    )
    joined_summary = await joined_run(developer, settings, joined)
    assert (await run_routes(vic, joined_summary))[0] is True
    changed = next(c.source_id for c in reference.changes if c.status in {"new", "changed"})
    await move(settings, "evidence", [stable_id(reference.id, changed, "source")], "seed-ica")

    # Then that run is hidden from vic too
    assert (await run_routes(vic, joined_summary))[0] is False


async def joined_run(client: httpx.AsyncClient, settings: Settings, revision: Any) -> Any:
    approved = ok(await client.get(f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}"))
    summary = Summary.model_validate(
        ok(
            await client.post(
                "/api/summaries", json={"name": "Joined counts", "request_id": str(uuid4())}
            ),
            201,
        )
    )
    version = SummaryVersion.model_validate(
        ok(
            await client.post(
                f"/api/summaries/{summary.id}/versions",
                json={
                    "dataset_id": revision.dataset_id,
                    "group_by": ["country"],
                    "measures": [{"op": "count", "name": "Rows"}],
                    "request_id": str(uuid4()),
                },
            ),
            201,
        )
    )
    from harbor.dataset_contracts import DatasetRevision

    value = DatasetRevision.model_validate(approved)
    return await publish_summary(
        client, await ready_summary(client, settings, SummaryFixture(summary, version, value))
    )


async def test_d11_dataset_rows_and_previews_are_filtered_per_reader(
    settings: Settings, client_as: Clients, lab: None
) -> None:
    developer, vic, cara = client_as("local-developer"), client_as("vic"), client_as("cara")

    # Given local-developer's approved people revision (T0001) and a published pipeline
    people = await create_people(developer)
    revision = await approve(developer, await finish_preview(developer, settings, people))
    dataset = people.dataset.id
    upload = people.upload.id

    # Then vic lists every definition
    for path in (
        "/api/datasets",
        f"/api/datasets/{dataset}/mappings",
        f"/api/datasets/{dataset}/quality-policies",
        PIPELINES,
    ):
        assert (await vic.get(path)).status_code == 200, path

    # And the upload's rows, revision, operations and join reference are hidden from her
    assert upload not in ids(ok(await vic.get(f"/api/datasets/{dataset}/uploads")))
    assert revision.id not in ids(ok(await vic.get(f"/api/datasets/{dataset}/revisions")))
    await same_as_unknown(
        vic,
        "GET",
        f"/api/datasets/{dataset}/revisions/{revision.id}",
        f"/api/datasets/{dataset}/revisions/{uuid4()}",
    )
    operations = await vic.get("/api/operations")
    assert operations.status_code == 200, operations.text
    assert revision.id not in operations.text and upload not in operations.text
    assert revision.id not in json.dumps(ok(await vic.get("/api/join-references")))
    await same_as_unknown(
        vic,
        "GET",
        f"/api/join-references/{dataset}/{revision.id}",
        f"/api/join-references/{dataset}/{uuid4()}",
    )

    # And cara reads them all
    assert upload in ids(ok(await cara.get(f"/api/datasets/{dataset}/uploads")))
    assert revision.id in (await cara.get("/api/operations")).text

    # Given an approved join J of a published reference R, and vic's Team reading T0001, then
    # R's upload moved to a source vic doesn't read, which hides J from her
    reference = await publish_pipeline(
        developer, await pipeline_preview(developer, settings, await pipeline_people(developer))
    )
    preview = await pipeline_preview(developer, settings, await join_fixture(developer, reference))
    joined = ok(
        await developer.post(
            f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve",
            json=join_decision(preview).model_dump(mode="json"),
            headers=org_fixture.APPROVER_HEADERS,
        )
    )
    await access(settings, "grant", "T0004", "T0001")
    await move(settings, "upload", [reference.upload_id], "seed-ica")

    # When vic and cara read the operations
    hers = await vic.get("/api/operations")
    full = await cara.get("/api/operations")

    # Then vic's answer is 200, with no upstream for J's dataset, and cara's names R
    assert hers.status_code == 200, hers.text
    [entry] = [o for o in hers.json() if o["dataset"]["id"] == joined["dataset_id"]]
    assert entry["upstream"] is None
    assert reference.id not in hers.text
    assert full.status_code == 200, full.text
    [held] = [o for o in full.json() if o["dataset"]["id"] == joined["dataset_id"]]
    assert held["upstream"]["revision_id"] == reference.id


async def test_d11_trigger_firings_follow_the_sources_their_condition_read(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, ben, cara = client_as("ana"), client_as("ben"), client_as("cara")

    # Given a nationality watch ana drafted and cara activated
    ok(await save_trigger(ana, WATCH, "watch-v1"), 201)
    ok(await activate_trigger(cara, WATCH["id"], 1, None, "watch-on", headers=None))

    # When a newer T0002 nationality becomes P1's primary, and the watch fires
    await candidate(settings, "P1", "nationality", "Malaysian", "T0002", date(2026, 6, 1))
    database = Database(settings)
    try:
        assert await evaluate_triggers(database.sessions) == 1
    finally:
        await database.close()

    # Then the firing records the sources its condition read
    async def recorded(session: Any) -> list[Any]:
        rows = await session.execute(text("SELECT read_sources FROM trigger_firings"))
        return [row[0] for row in rows]

    [read_sources] = await write(settings, recorded)
    assert "T0002" in read_sources

    # And ben, a reader of T0002 and seed-spf, sees it, and ana, who sees P1, doesn't
    firings = f"/api/triggers/{WATCH['id']}/firings"
    [bens] = ok(await ben.get(firings))
    assert ok(await ana.get(firings)) == []

    # And its drafted proposal, cara's, is named to cara and not to ben, who may not see it
    [caras] = ok(await cara.get(firings))
    assert caras["proposal_id"] is not None
    assert caras["proposal_id"] not in ids((await workspace_of(ben))["proposals"])
    assert bens.get("proposal_id") is None


async def test_d11_types_and_action_types_are_visible_to_every_user(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, vic, cara = client_as("ana"), client_as("vic"), client_as("cara")

    # Given ana's action type draft and trigger draft
    ok(
        await ana.post(
            "/api/action-types/check_file/versions",
            json={
                "request_id": str(uuid4()),
                "definition": {
                    "id": "check_file",
                    "label": "Check the file",
                    "edits": [{"op": "create_task", "title": "Check the file"}],
                },
            },
        ),
        201,
    )
    ok(await save_trigger(ana, WATCH, "watch-v1"), 201)

    # Then vic reads the same definitions as cara
    for path in ("/api/types", "/api/action-types", "/api/triggers"):
        hers, caras = await vic.get(path), await cara.get(path)
        assert (hers.status_code, caras.status_code) == (200, 200), path
        assert hers.json() == caras.json(), path
    assert "check_file" in (await vic.get("/api/action-types")).text
    assert WATCH["id"] in (await vic.get("/api/triggers")).text


async def test_d11_trigger_definitions_drop_linked_objects_the_reader_cannot_see(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, vic = client_as("ana"), client_as("vic")
    await access(settings, "grant", "T0004", "seed-ica")
    p1 = {"link_type": "employed_by", "object_id": "P1", "direction": "either"}
    o2 = {"link_type": "employed_by", "object_id": "O2", "direction": "either"}

    # Given ana's watch linked to P1 (seed-spf) and O2 (seed-ica), then a version linked to P1 only
    linked = WATCH | {"id": "linked_watch", "watch": WATCH["watch"] | {"linked_to": [p1, o2]}}
    ok(await save_trigger(ana, linked, "linked-v1"), 201)
    alone = linked | {"watch": WATCH["watch"] | {"linked_to": [p1]}}
    ok(await save_trigger(ana, alone, "linked-v2"), 201)

    # When vic, who reads seed-ica and not seed-spf, reads the definitions
    listed = await vic.get("/api/triggers")
    versions = await vic.get("/api/triggers/linked_watch/versions")

    # Then the P1 entries are absent, with no placeholder, and both versions still list
    [entry] = [e for e in ok(listed) if e["definition"]["id"] == "linked_watch"]
    assert entry["definition"]["watch"]["linked_to"] == []
    assert [v["watch"]["linked_to"] for v in ok(versions)] == [[], [o2]]
    for body in (listed.text, versions.text):
        assert '"P1"' not in body
        assert "hidden" not in body

    # And ana, once she reads both sources, reads every stored entry
    await access(settings, "grant", "T0003", "seed-ica")
    assert [v["watch"]["linked_to"] for v in ok(await ana.get(versions.url.path))] == [
        [p1],
        [p1, o2],
    ]


async def test_activating_a_trigger_that_names_a_hidden_object_answers_like_an_unknown_object(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, ben = client_as("ana"), client_as("ben")
    await access(settings, "revoke", "T0002", "seed-spf")

    # Given ana's watch linked to P1 (seed-spf), and her watch linked to an id no object has
    for watch_id, object_id in (("hid_watch", "P1"), ("rnd_watch", f"OBJ-{uuid4()}")):
        linked = [{"link_type": "employed_by", "object_id": object_id, "direction": "either"}]
        definition = WATCH | {"id": watch_id, "watch": WATCH["watch"] | {"linked_to": linked}}
        ok(await save_trigger(ana, definition, f"{watch_id}-v1"), 201)
    assert (await ben.get("/api/objects/P1")).status_code == 404

    # When ben, of the approve-capable T0002 that no longer reads seed-spf, activates each
    activation = {"version": 1, "expected_active_version": None}
    hidden = await ben.post(
        "/api/triggers/hid_watch/activation", json=activation | {"request_id": "hid-watch-on"}
    )
    unknown = await ben.post(
        "/api/triggers/rnd_watch/activation", json=activation | {"request_id": "rnd-watch-on"}
    )

    # Then both answers are the same refusal, byte for byte, and neither trigger is active
    assert (hidden.status_code, hidden.content) == (unknown.status_code, unknown.content)
    assert {k: v for k, v in hidden.headers.items() if k != "date"} == {
        k: v for k, v in unknown.headers.items() if k != "date"
    }
    assert hidden.status_code == 403, hidden.text
    assert hidden.json() == {
        "detail": "You can't read every record or document this change touches"
    }
    statuses = {e["definition"]["id"]: e["status"] for e in ok(await ben.get("/api/triggers"))}
    assert (statuses["hid_watch"], statuses["rnd_watch"]) == ("inactive", "inactive")

    # And once T0002 reads seed-spf again, ben activates the watch on P1
    await access(settings, "grant", "T0002", "seed-spf")
    again = await ben.post(
        "/api/triggers/hid_watch/activation", json=activation | {"request_id": "hid-watch-on-2"}
    )
    assert again.status_code == 200, again.text


async def test_deleting_a_saved_view_answers_what_reading_it_shows(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    vic = client_as("vic")

    # Given vic's saved view of P1 and O2, saved while T0004 read seed-spf and seed-ica
    await access(settings, "grant", "T0004", "seed-spf", "seed-ica")
    view = f"/api/graph/views/{uuid4()}"
    nodes = [{"id": "P1", "x": 0, "y": 0}, {"id": "O2", "x": 1, "y": 1}]
    ok(await vic.put(view, json={"name": "Pair", "expected_version": 0, "state": {"nodes": nodes}}))

    # When seed-spf is revoked, and vic reads the view, then deletes it
    await access(settings, "revoke", "T0004", "seed-spf")
    read = ok(await vic.get(view))
    deleted = await vic.delete(view, params={"expected_version": 1})

    # Then the delete answers exactly what the read showed: O2, and no trace of P1
    assert [node["id"] for node in read["state"]["nodes"]] == ["O2"]
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == read
    assert '"P1"' not in deleted.text
    assert (await vic.get(view)).status_code == 404


async def test_a_saved_object_set_drops_linked_objects_its_owner_can_no_longer_see(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    vic = client_as("vic")
    p1 = {"link_type": "employed_by", "object_id": "P1", "direction": "either"}
    o2 = {"link_type": "employed_by", "object_id": "O2", "direction": "either"}
    stored = {
        "kind": "union",
        "sets": [
            {"kind": "base", "types": ["person"], "linked_to": [p1, o2]},
            {"kind": "around", "of": {"kind": "base", "linked_to": [p1]}},
        ],
    }

    def without_p1(node: Any) -> Any:
        if isinstance(node, list):
            names_p1 = [isinstance(item, dict) and item.get("object_id") == "P1" for item in node]
            return [without_p1(item) for item, drop in zip(node, names_p1, strict=True) if not drop]
        if isinstance(node, dict):
            return {key: without_p1(value) for key, value in node.items()}
        return node

    # Given vic's saved set linked to P1 and O2, saved while T0004 read seed-spf and seed-ica
    await access(settings, "grant", "T0004", "seed-spf", "seed-ica")
    saved = f"/api/object-sets/saved/{uuid4()}"
    put = ok(await vic.put(saved, json={"name": "Pair", "set": stored}))
    assert '"P1"' in json.dumps(put)

    # When seed-spf is revoked, and vic lists, reads and deletes the set
    await access(settings, "revoke", "T0004", "seed-spf")
    listed = await vic.get("/api/object-sets/saved")
    read = await vic.get(saved)
    deleted = await vic.delete(saved, params={"expected_version": 1})

    # Then every answer is the same definition without the P1 entries, with no placeholder
    assert read.status_code == 200, read.text
    assert read.json() == without_p1(put)
    assert read.json()["set"]["sets"][0]["linked_to"] == [o2]
    assert read.json()["set"]["sets"][1]["of"]["linked_to"] == []
    assert ok(listed) == [read.json()]
    assert deleted.status_code == 200, deleted.text
    assert deleted.json() == read.json()
    for body in (listed.text, read.text, deleted.text):
        assert '"P1"' not in body
        assert "hidden" not in body
    assert (await vic.get(saved)).status_code == 404


async def test_replaying_an_upload_whose_rows_are_partly_hidden_answers_what_the_upload_list_shows(  # noqa: E501  # the rule's name
    settings: Settings, client_as: Clients, lab: None
) -> None:
    developer, ana, cara = client_as("local-developer"), client_as("ana"), client_as("cara")
    raw = b"id,name,country\n001,Ada,GB\n002,Bea,US\n"

    # Given local-developer's approved people upload (T0001), read by ana's Team, whose first
    # row's evidence was moved to seed-ica, which ana's Team doesn't read
    people = await create_people(developer, raw)
    revision = await approve(developer, await finish_preview(developer, settings, people))
    await access(settings, "grant", "T0003", "T0001")
    first = revision.changes[0].source_id
    await move(settings, "evidence", [stable_id(revision.id, first, "source")], "seed-ica")
    uploads = f"{PREFIX}/{people.dataset.id}/uploads"
    [listed] = ok(await ana.get(uploads))
    assert (listed["row_count"], "Ada" in json.dumps(listed)) == (1, False)

    # When ana uploads the identical bytes again
    replayed = await ana.post(
        f"{uploads}?filename=people.csv", content=raw, headers={"Content-Type": "text/csv"}
    )

    # Then she gets the upload exactly as her list shows it, with no hidden row or count
    assert replayed.status_code == 201, replayed.text
    assert replayed.json() == listed
    assert "Ada" not in replayed.text
    assert ok(await ana.get(uploads)) == [listed]

    # And cara, who reads seed-ica, replays it with both rows
    full = await cara.post(
        f"{uploads}?filename=people.csv", content=raw, headers={"Content-Type": "text/csv"}
    )
    assert (full.status_code, full.json()["id"], full.json()["row_count"]) == (
        201,
        listed["id"],
        2,
    )


async def test_replaying_another_users_trigger_request_id_is_refused_like_any_other_mismatch(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, vic = client_as("ana"), client_as("vic")
    p1 = {"link_type": "employed_by", "object_id": "P1", "direction": "either"}

    # Given ana's watch linked to P1 (seed-spf), saved under her request id
    stored = WATCH | {"id": "hid_w", "watch": WATCH["watch"] | {"linked_to": [p1]}}
    saved = ok(await save_trigger(ana, stored, "hid-w-v1"), 201)
    [shown] = ok(await vic.get("/api/triggers/hid_w/versions"))
    assert shown["watch"]["linked_to"] == []

    # When vic, who doesn't read seed-spf, sends that request id with ana's definition, and
    # with the definition as vic reads it
    guessed = await save_trigger(vic, stored, "hid-w-v1")
    redacted = await save_trigger(vic, stored | {"watch": WATCH["watch"]}, "hid-w-v1")

    # Then both are the same refusal, byte for byte, and no definition is echoed
    assert (guessed.status_code, guessed.content) == (redacted.status_code, redacted.content)
    assert guessed.status_code == 409, guessed.text
    assert guessed.json() == {"detail": "Request ID already used for another definition"}

    # And ana's own replay still answers her saved definition, and nothing else was saved
    again = await save_trigger(ana, stored, "hid-w-v1")
    assert (again.status_code, again.json()) == (201, saved)
    assert len(ok(await ana.get("/api/triggers/hid_w/versions"))) == 1


async def test_d11_conversations_are_their_owners_and_hide_turns_with_unreadable_references(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    # Given ana's evidence turn, which retrieved E1 from seed-spf
    ana = client_as("ana")
    url, turn = await evidence_turn(ana, settings, "Who works for Northwind Trading?")

    # Then her conversation is not found for anyone else, as an unknown one
    for reader in ("ben", "cara"):
        refusal = await same_as_unknown(
            client_as(reader), "GET", url, f"/api/conversations/{uuid4()}"
        )
        assert refusal.status_code == 404

    # When T0003 stops reading seed-spf
    await access(settings, "revoke", "T0003", "seed-spf")

    # Then her turn shows as the notice
    assert ok(await ana.get(url))["turns"] == [
        {"id": turn, "sequence": 1, "hidden": True, "notice": "This turn is no longer available."}
    ]


async def member_of(settings: Settings, staff_id: str, *, needs_team: bool = True) -> Any:
    async def read(session: Any) -> Any:
        return await require_member(session, Identity(id=staff_id), needs_team=needs_team)

    return await write(settings, read)


async def test_d11_admin_events_and_the_registry_reach_system_admins_only(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    from fastapi import HTTPException

    from harbor.auth import require_admin

    # Given a Team-less user who is not an admin
    await write(
        settings,
        lambda session: org_store.create_user(
            session, "local-developer", staff_id="nobody", display_name="Nobody"
        ),
    )
    refused_users = [
        await member_of(settings, "ana"),
        Identity(id="ida"),
        await member_of(settings, "nobody", needs_team=False),
    ]

    # Then the admin gate refuses each of them, and passes zoe and local-developer
    for user in refused_users:
        with pytest.raises(HTTPException) as refusal:
            require_admin(user)
        assert (refusal.value.status_code, refusal.value.detail) == (403, ADMINS_ONLY)
    for staff_id in ("zoe", "local-developer"):
        assert require_admin(await member_of(settings, staff_id, needs_team=False)).id == staff_id

    # And no body vic reads names a source label she doesn't read
    await access(settings, "grant", "T0004", "seed-spf")
    labels = [s.label for s in await write(settings, org_store.list_sources)]
    readable = {"seed-spf", "seed-mas-tip-off", "T0004"}
    hidden_labels = [
        s.label for s in await write(settings, org_store.list_sources) if s.id not in readable
    ]
    assert labels
    vic = client_as("vic")
    for path in ("/api/workspace", "/api/objects/P1", "/api/objects/O1"):
        body = (await vic.get(path)).text
        assert [label for label in hidden_labels if f'"{label}"' in body] == [], path


async def test_visibility_for_counts_every_family_source_as_in_use(
    settings: Settings, client_as: Clients
) -> None:
    # Given an empty graph and ben's note, the only record in T0002's source
    assert await visibility_of(settings, "vic") is ALLOW_ALL
    ok(await client_as("ben").post("/api/notes", json={"body": "The only T0002 record"}))

    # Then vic, who doesn't read T0002, reads by her source policy
    assert isinstance(await visibility_of(settings, "vic"), SourcePolicy)

    # And once her Team reads T0002 she reads every source in use
    await access(settings, "grant", "T0004", "T0002")
    assert await visibility_of(settings, "vic") is ALLOW_ALL

    # And gil's dashboard (T0005) counts the same way
    ok(
        await client_as("gil").post(
            "/api/dashboards",
            json={"title": "Compliance board", "panels": [], "request_id": str(uuid4())},
        ),
        201,
    )
    assert isinstance(await visibility_of(settings, "vic"), SourcePolicy)
    await access(settings, "grant", "T0004", "T0005")
    assert await visibility_of(settings, "vic") is ALLOW_ALL


async def job_ids(client: httpx.AsyncClient) -> tuple[set[str], set[str]]:
    listed = ids(ok(await client.get("/api/jobs")))
    fed = {j for e in (await feed(client))["entries"] for j in e["jobs"]}
    return listed, fed


async def test_jobs_follow_the_subjects_they_preview(
    settings: Settings, client_as: Clients, lab: None
) -> None:
    developer, vic = client_as("local-developer"), client_as("vic")

    # Given a published run over two revisions (T0001), and a join preview of R0 left unapproved
    first, second, run = await two_revision_summary(developer, settings)
    reference = await publish_pipeline(
        developer, await pipeline_preview(developer, settings, await pipeline_people(developer))
    )
    joined = await pipeline_preview(developer, settings, await join_fixture(developer, reference))
    await access(settings, "grant", "T0004", "T0001")

    # Then vic, a reader of T0001, sees both previews' jobs
    listed, fed = await job_ids(vic)
    assert {run.job_id, joined.job_id, second.job_id} <= listed
    assert {run.job_id, joined.job_id} <= fed

    # When c1's evidence (written by the first revision) and R0's upload move to seed-ica
    await move(settings, "evidence", [stable_id(first.id, "c1", "source")], "seed-ica")
    await move(settings, "upload", [reference.upload_id], "seed-ica")

    # Then vic sees neither job, though the join preview's own upload is hers to read
    listed, fed = await job_ids(vic)
    assert {run.job_id, joined.job_id} & (listed | fed) == set()
    assert second.job_id in listed

    # And cancelling the hidden preview's job answers exactly as an unknown id does
    await same_as_unknown(
        vic, "POST", f"/api/runs/{joined.job_id}/cancel", f"/api/runs/{uuid4()}/cancel"
    )

    # And chat and admin-test jobs never list, even for their owner's readers
    async def plant(session: Any) -> None:
        for kind in ("chat", "admin_test"):
            session.add(
                JobRow(
                    id=f"{kind}-job",
                    user_id="cara",
                    kind=kind,
                    status="completed",
                    payload_json="{}",
                )
            )

    await write(settings, plant)
    for reader in ("vic", "cara"):
        assert {"chat-job", "admin_test-job"} & (await job_ids(client_as(reader)))[0] == set()


async def test_the_jobs_list_pages_past_hidden_jobs_to_the_newest_twenty_the_reader_sees(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    # Given 25 older investigate jobs that cite nothing, and 250 newer ones citing E1 (seed-spf)
    start = datetime(2026, 1, 1, tzinfo=UTC)

    def job(number: int, cited: list[str]) -> JobRow:
        created = start + timedelta(minutes=number)
        run = Run(
            id=f"run-{number:03}",
            question="Who is Ada Lim?",
            status="completed",
            mode="evidence_search",
            created_at=created.isoformat(),
            steps=[ToolStep(tool="search", summary="Searched", evidence_ids=cited)],
        )
        return JobRow(
            id=f"job-{number:03}",
            user_id="cara",
            kind="investigate",
            status="completed",
            payload_json=run.model_dump_json(),
            created_at=created,
        )

    async def plant(session: Any) -> None:
        session.add_all([job(n, []) for n in range(25)])
        session.add_all([job(n, ["E1"]) for n in range(25, 275)])

    await write(settings, plant)

    # When vic, who reads no E1, and cara, who reads it, list the jobs
    vics = [j["id"] for j in ok(await client_as("vic").get("/api/jobs"))]
    caras = [j["id"] for j in ok(await client_as("cara").get("/api/jobs"))]

    # Then each gets the newest twenty she may see
    assert vics == [f"job-{n:03}" for n in range(24, 4, -1)]
    assert caras == [f"job-{n:03}" for n in range(274, 254, -1)]


async def test_a_firing_stored_without_its_sources_shows_only_to_full_readers(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    # Given a watch, and a firing on P1 stored as before Task 15, with no read sources
    ana, cara = client_as("ana"), client_as("cara")
    ok(await save_trigger(ana, WATCH, "watch-v1"), 201)

    async def plant(session: Any) -> None:
        session.add(
            TriggerFiringRow(
                id=str(uuid4()),
                trigger_id=WATCH["id"],
                version=1,
                dedupe_key="legacy-firing",
                change_seq=1,
                object_id="P1",
                outcome="skipped",
                detail="",
            )
        )

    await write(settings, plant)
    firings = f"/api/triggers/{WATCH['id']}/firings"

    # Then cara, a reader of every source, sees it, and ana, who sees P1, doesn't
    assert len(ok(await cara.get(firings))) == 1
    assert ok(await ana.get(firings)) == []


async def test_an_import_batch_follows_its_seed_sources(
    settings: Settings,
    client_as: Clients,
    org: org_fixture.Org,
    jade: None,  # noqa: F811
) -> None:
    # Given a staged seed import batch, whose rows carry every seed source
    batch = ok(await client_as("cara").post("/api/imports/preview"))["id"]

    # Then cara and ben, readers of every seed source, list it and open its files
    for reader in ("cara", "ben"):
        client = client_as(reader)
        assert batch in ids(ok(await client.get("/api/imports")))
        for suffix in ("source", "canonical"):
            opened = await client.get(f"/api/imports/{batch}/{suffix}")
            assert opened.status_code == 200, opened.text

    # And ana and vic, who don't read every seed source, don't see it at all
    for reader in ("ana", "vic"):
        client = client_as(reader)
        assert batch not in json.dumps(ok(await client.get("/api/imports")))
        for suffix in ("source", "canonical"):
            await same_as_unknown(
                client, "GET", f"/api/imports/{batch}/{suffix}", f"/api/imports/{uuid4()}/{suffix}"
            )


async def test_a_reader_of_every_source_gets_every_family_unchanged(
    settings: Settings, client_as: Clients, qa: None
) -> None:
    ana, ben, cara = client_as("ana"), client_as("ben"), client_as("cara")

    # Given a note, a hypothesis, a proposal, a task, ana's conversation and chat job, and an
    # admin test job of local-developer's
    ok(await ben.post("/api/notes", json={"body": "Check the manifests"}))
    await add_hypothesis(settings, "H-spf", "seed-spf", "E1", "E3")
    task = await propose(ben, title="Check the bank records")
    ok(await cara.post(f"/api/proposals/{task['id']}/review", json=APPROVE))
    await propose(ana, evidence_ids=["E1"], quote=QUOTE)
    url, chat_job = await evidence_turn(ana, settings, "Who works for Northwind Trading?")

    async def admin_test(session: Any) -> None:
        session.add(
            JobRow(
                id="admin-test-job",
                user_id="local-developer",
                kind="admin_test",
                status="completed",
                payload_json="{}",
            )
        )

    await write(settings, admin_test)
    await plant_audit(settings, ("local-developer", "personal_ai.tested", "admin-test-job"))
    assert await visibility_of(settings, "cara") is ALLOW_ALL

    # When cara reads the workspace
    seen = await workspace_of(cara)

    # Then it is the stored workspace, without the events naming others' private records
    async def stored(session: Any) -> dict[str, Any]:
        return (await workspace_with_runs(session)).model_dump(mode="json")

    expected = await write(settings, stored)
    private = {url.rsplit("/", 1)[1], chat_job, "admin-test-job"}
    expected["audit"] = [e for e in expected["audit"] if e["target_id"] not in private]
    assert seen == expected
    assert all(seen[family] for family in ("notes", "hypotheses", "proposals", "tasks", "audit"))
