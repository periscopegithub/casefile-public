"""The suggest_graph_view assistant tool: up to ten visible objects, cited, and nothing written.

A member who can't read the seed-secret source cannot see H; the owner can.
"""

import json
import re
from collections.abc import AsyncIterator, Mapping
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from qa_scripted_provider import ScriptedConnection
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession
from test_organisation_ai import INVESTIGATOR, organisation, people, turn
from type_change_support import SECRET_SOURCE

from harbor import org_store
from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalToolCall,
    AnalyticalToolResult,
    EvidenceReference,
)
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.analytical_tools import execute_tool
from harbor.assistant.tool_plugins.suggest_graph_view.tool import suggest_graph_view
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_records import IngestionSession
from harbor.evidence_files import write_payload
from harbor.graph_contracts import GraphViewState
from harbor.graph_views import GraphViewRow
from harbor.ontology_contracts import (
    EndpointPair,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    SourceReference,
)
from harbor.ontology_writes import Cause
from harbor.schemas import Evidence, Workspace, WorkspaceMeta
from harbor.source_policy import visibility_for
from harbor.store import load_workspace, save_workspace_with_ontology
from harbor.viewer_workspace import assistant_scope
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
ROOT = Path(__file__).parents[1]
OWNER = "local-developer"
VIEWER = "graph-view-viewer"
MEMBERS = {f"M{i}": f"Member {'abcdefgh'[i - 1]}" for i in range(1, 9)}
NAMES = {"A": "Alpha", "B": "Bravo", "C": "Charlie", "H": "Hidden person", **MEMBERS}
TEXTS = {
    "EV-A": "Alpha is in the register.",
    "EV-B": "Bravo is in the register.",
    "EV-H": "secret-view-token: a hidden person.",
}
QUOTES = {"A": ("EV-A", "Alpha"), "B": ("EV-B", "Bravo"), "H": ("EV-H", "a hidden person")}
VISIBLE = ["A", "B", "C", *MEMBERS]
WITHHELD = ("EV-H", "view-token", "Hidden person")
UNAVAILABLE = (
    '{"data":{"error":"unavailable","message":"Reference is unavailable"},"references":[]}'
)
IDS = "object_ids must list 1-10 distinct object ids"
SAVED_VIEW = "00000000-0000-4000-8000-000000000001"
WRITES = re.compile(r"^\s*(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|CREATE|ALTER|DROP)\b", re.I)


def stored(settings: Settings, evidence_id: str, content: str) -> Evidence:
    return Evidence(
        id=evidence_id,
        title=f"Record {evidence_id}",
        kind="text",
        content=content,
        occurred_at="2024-01-01",
        sha256=sha256(content.encode()).hexdigest(),
        file_sha256=write_payload(settings.data_dir, content.encode()),
        data_source_id=SECRET_SOURCE if evidence_id == "EV-H" else "",
    )


def source_of(object_id: str) -> SourceReference | None:
    if object_id not in QUOTES:
        return None
    evidence_id, quote = QUOTES[object_id]
    content = TEXTS[evidence_id]
    return SourceReference(
        evidence_id=evidence_id,
        version=1,
        sha256=sha256(content.encode()).hexdigest(),
        locator="lines 1-end",
        quote=quote,
    )


async def seed(
    settings: Settings, members: Mapping[str, org_fixture.HelperRole] | None = None
) -> None:
    # Given eleven visible people (A and B with sources, the rest without), a person H whose
    # name and source are in seed-secret, a link between A and B, and one saved graph view.
    people_only = [EndpointPair(source="person", target="person")]
    workspace = Workspace(
        meta=WorkspaceMeta(title="Graph views", description="suggest_graph_view tool tests"),
        evidence=[stored(settings, i, content) for i, content in TEXTS.items()],
        hypotheses=[],
        ontology=OntologySnapshot(
            object_types=[ObjectType(id="person", label="Person", properties=[])],
            link_types=[LinkType(id="knows", label="Knows", allowed_pairs=people_only)],
            objects=[
                ObjectRecord(
                    id=i,
                    type_id="person",
                    name=name,
                    source=source_of(i),
                    name_source_id=SECRET_SOURCE if i == "H" else "",
                )
                for i, name in NAMES.items()
            ],
            assertions=[],
            links=[
                LinkRecord(
                    id="L-AB", type_id="knows", source_id="A", target_id="B", evidence_ids=["EV-A"]
                )
            ],
        ),
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for user_id, role in (members or {OWNER: "reviewer", VIEWER: "investigator"}).items():
                await org_fixture.add_member(session, user_id, role)
            await org_fixture.register_source(session, "Secret", readers=(org_store.ROOT.id,))
            await save_workspace_with_ontology(
                session, workspace, Cause("test", "setup", "graph-view-tool")
            )
        async with database.sessions.begin() as session:
            session.add(
                GraphViewRow(
                    user_id=OWNER,
                    id=SAVED_VIEW,
                    name="Saved view",
                    version=1,
                    payload=GraphViewState().model_dump(mode="json"),
                )
            )
    finally:
        await database.close()


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    await seed(settings)
    database = Database(settings)
    try:
        yield database
    finally:
        await database.close()


async def scope_for(session: AsyncSession, settings: Settings, user_id: str) -> IngestionSession:
    # The workspace and visibility are built the way the analytical engine builds them.
    workspace = await assistant_scope(
        session, await load_workspace(session, ontology=False), user_id
    )
    user = Identity(id=user_id)
    visibility = await visibility_for(session, user)
    return IngestionSession(session, settings, user, workspace, visibility)


async def run(
    database: Database, settings: Settings, user: str = VIEWER, **fields: Any
) -> AnalyticalToolResult:
    async with database.sessions() as session:
        scope = await scope_for(session, settings, user)
        call = AnalyticalToolCall(tool="suggest_graph_view", **fields)
        return await execute_tool(scope, call, suggest_graph_view)


async def items(
    database: Database, settings: Settings, user: str = VIEWER, **fields: Any
) -> list[AnalyticalToolResult]:
    async with database.sessions() as session:
        scope = await scope_for(session, settings, user)
        call = AnalyticalToolCall(tool="suggest_graph_view", **fields)
        found, context = await suggest_graph_view(scope, call)
        assert context is None
        return list(found)


def cited(item: AnalyticalToolResult) -> list[tuple[str, str]]:
    return [(r.evidence_id, r.quote) for r in item.references if isinstance(r, EvidenceReference)]


def brief(*ids: str) -> list[dict[str, str]]:
    return [{"id": i, "name": NAMES[i], "type_id": "person"} for i in ids]


async def counts(database: Database) -> tuple[int, int]:
    async with database.sessions() as session:
        views = await session.scalar(text("SELECT count(*) FROM graph_views"))
        versions = await session.scalar(text("SELECT count(*) FROM ontology_record_versions"))
    return int(views or 0), int(versions or 0)


async def test_visible_objects_are_listed_in_the_given_order_with_their_sources(
    settings: Settings, database: Database
) -> None:
    # When a member who can't read seed-secret suggests C, A and B.
    found = await items(database, settings, object_ids=("C", "A", "B"))

    # Then each object is one item in the order given, citing its own source when it has one,
    # quoted as stored.
    assert [item.data for item in found] == brief("C", "A", "B")
    assert [cited(item) for item in found] == [[], [("EV-A", "Alpha")], [("EV-B", "Bravo")]]
    assert all(r.id.startswith("evidence:") for item in found for r in item.references)

    # And the executed tool returns all of it on one page, with nothing withheld in it.
    result = await run(database, settings, object_ids=("C", "A", "B"))
    data = result.data
    assert isinstance(data, dict)
    assert (data["total"], data["offset"], data["next_offset"], data["context"]) == (
        3,
        0,
        None,
        None,
    )
    assert data["items"] == [item.data for item in found]
    assert len(result.references) == 2
    dumped = result.model_dump_json()
    assert [token for token in WITHHELD if token in dumped] == []


async def test_one_or_ten_objects_are_accepted(settings: Settings, database: Database) -> None:
    single = await run(database, settings, object_ids=("B",))
    ten = await run(database, settings, object_ids=tuple(reversed(VISIBLE[:10])))

    assert isinstance(single.data, dict) and single.data["items"] == brief("B")
    assert isinstance(ten.data, dict)
    assert ten.data["items"] == brief(*reversed(VISIBLE[:10]))
    assert (ten.data["total"], ten.data["next_offset"]) == (10, None)


async def test_a_holder_of_the_marking_can_suggest_the_hidden_object(
    settings: Settings, database: Database
) -> None:
    found = await items(database, settings, OWNER, object_ids=("H", "A"))

    assert [item.data for item in found] == brief("H", "A")
    assert [cited(item) for item in found] == [[("EV-H", "a hidden person")], [("EV-A", "Alpha")]]


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"object_ids": ()},
        {"object_id": "A"},
        {"object_ids": tuple(VISIBLE)},
        {"object_ids": (*VISIBLE, "H")},
        {"object_ids": tuple(f"NOPE{i}" for i in range(12))},
        {"object_ids": ("A", "B", "A")},
        {"object_ids": ("H", "H")},
    ],
)
async def test_an_empty_list_too_many_or_repeated_ids_explain_themselves(
    settings: Settings, database: Database, fields: dict[str, Any]
) -> None:
    result = await run(database, settings, **fields)

    assert result.data == {
        "items": [],
        "total": 0,
        "offset": 0,
        "next_offset": None,
        "context": {"error": "invalid_arguments", "message": IDS},
    }
    assert result.references == ()


@pytest.mark.parametrize(
    ("user", "ids"),
    [
        (VIEWER, ("A", "H")),
        (VIEWER, ("H",)),
        (VIEWER, ("H", "A", "B")),
        (VIEWER, ("A", "NOPE")),
        (VIEWER, ("NOPE",)),
        (OWNER, ("A", "NOPE")),
        # A link is not an object, so its id is unknown here.
        (OWNER, ("A", "L-AB")),
    ],
)
async def test_any_hidden_or_unknown_id_makes_the_whole_call_unavailable(
    settings: Settings, database: Database, user: str, ids: tuple[str, ...]
) -> None:
    result = await run(database, settings, user, object_ids=ids)

    # Then no partial list is returned, and a hidden id reads exactly like an unknown one.
    assert result.model_dump_json() == UNAVAILABLE


async def test_the_tool_writes_nothing(settings: Settings, database: Database) -> None:
    # Given one saved graph view and the workspace's record history.
    before = await counts(database)
    assert before[0] == 1 and before[1] > 0
    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(args[2])

    # When valid, invalid and unavailable suggestions run as both members.
    event.listen(Engine, "before_cursor_execute", record)
    try:
        for user, ids in (
            (VIEWER, ("C", "A", "B")),
            (OWNER, ("H", "A")),
            (VIEWER, ("A", "H")),
            (VIEWER, ("A", "A")),
            (VIEWER, tuple(VISIBLE)),
        ):
            await run(database, settings, user, object_ids=ids)
    finally:
        event.remove(Engine, "before_cursor_execute", record)

    # Then only reads reached the database, and no saved view or history row was added.
    assert any("ontology_objects" in statement for statement in statements)
    assert [statement for statement in statements if WRITES.match(statement)] == []
    assert await counts(database) == before


async def test_the_same_call_hashes_identically(settings: Settings, database: Database) -> None:
    first = await run(database, settings, object_ids=("B", "C", "A"))
    second = await run(database, settings, object_ids=("B", "C", "A"))

    assert first.model_dump_json() == second.model_dump_json()
    digest = sha256(first.model_dump_json().encode()).hexdigest()
    assert digest == sha256(second.model_dump_json().encode()).hexdigest()


def test_scripted_view_scenarios_call_only_when_suggest_graph_view_is_offered(
    tmp_path: Path,
) -> None:
    connection = ScriptedConnection(tmp_path, OWNER, None)
    context = AnalyticalContext()
    offered = ("search_evidence", "suggest_graph_view")
    view = '{"tool": "suggest_graph_view", "object_ids": ["A", "B", "C"]}'

    assert connection.calls("view", 0, context, "QA:view A B C", offered) == [view]
    assert connection.calls("view", 0, context, "QA:view A B C", offered[:1]) == []
    assert connection.calls("view", 1, context, "QA:view A B C", offered) == []
    assert connection.calls("view", 0, context, "QA:view", offered) == []

    [many] = connection.calls("view_many", 0, context, "QA:view_many", offered)
    call = AnalyticalToolCall.model_validate_json(many)
    assert call.tool == "suggest_graph_view"
    assert len(call.object_ids) == len(set(call.object_ids)) == 11
    assert connection.calls("view_many", 0, context, "QA:view_many", offered[:1]) == []
    assert connection.calls("view_many", 1, context, "QA:view_many", offered) == []


async def ask(client: httpx.AsyncClient, question: str) -> tuple[str, str]:
    created = await client.post("/api/conversations", json={})
    url = f"/api/conversations/{created.json()['id']}"
    body = {"question": question, "selected_ids": [], "mode": "personal"}
    sent = await client.post(url + "/turns", json={**body, "request_id": str(uuid4())})
    assert sent.status_code == 202, sent.text
    return url, sent.json()["id"]


@pytest.mark.parametrize(
    ("question", "steps", "cites", "shown"),
    [
        ("QA:view A B C", ["suggest_graph_view"], True, True),
        ("QA:view_many", ["suggest_graph_view"], False, False),
    ],
)
async def test_scripted_turns_cite_the_suggestion_or_abstain(
    settings: Settings,
    tmp_path: Path,
    question: str,
    steps: list[str],
    cites: bool,
    shown: bool,
) -> None:
    # Given the scripted provider, and an investigator who can't read seed-secret.
    log = tmp_path / "scripted.jsonl"
    overlay = tmp_path / "scripted.yml"
    overlay.write_text(
        (ROOT / "tests/qa_profiles/scripted.yml").read_text() + f"    config:\n      log: {log}\n",
        encoding="utf-8",
    )
    config = organisation(settings, assistant_profile_patch=None, assistant_profile_overlay=overlay)
    await seed(config, {OWNER: "reviewer", INVESTIGATOR: "investigator"})
    database = Database(config)
    try:
        views = (await counts(database))[0]
        async with people(config) as clients:
            investigator = clients["investigator"]

            # When the investigator asks.
            url, run_id = await ask(investigator, question)
            await run_worker(config, once=True)
            run = await turn(investigator, url)
            response = await investigator.get(url + f"/turns/{run_id}/trace")
        after = (await counts(database))[0]
        async with database.sessions() as session:
            row = await session.get(AnalyticalTraceRow, run_id)
            assert row is not None
            trace = json.loads(row.payload_json)
    finally:
        await database.close()

    # Then the turn completes; it cites the suggested objects only when the tool ran and
    # returned references, and eleven ids are a completed step with nothing to cite.
    assert run["status"] == "completed", run
    assert [step["call"]["tool"] for step in trace["tools"]] == steps
    assert all(step["outcome"] == "completed" for step in trace["tools"])
    assert bool(trace["tools"] and trace["tools"][0]["reference_ids"]) is cites
    if cites:
        assert trace["tools"][0]["call"]["object_ids"] == ["A", "B", "C"]
    result = run["analytical_result"]
    assert result["abstained"] is not cites
    assert bool(result["claims"]) is cites
    # And no graph view was saved.
    assert after == views == 1
    # And a trace naming ids that do not exist is not found for an investigator under a
    # source policy, exactly as one naming a hidden object.
    assert response.status_code == (200 if shown else 404), response.text
    assert response.json() == (trace if shown else {"detail": "Conversation turn not found"})
    logged = response.text + json.dumps(run)
    assert [token for token in WITHHELD if token in logged] == []
