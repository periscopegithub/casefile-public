import json
from collections.abc import AsyncIterator, Mapping
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from qa_scripted_provider import ScriptedConnection
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from test_organisation_ai import INVESTIGATOR, organisation, people
from type_change_support import SECRET_SOURCE

from harbor import org_store
from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalToolCall,
    AnalyticalToolResult,
    EvidenceReference,
)
from harbor.analytical_references import MAX_OUTPUT_BYTES, PAGE_SIZE
from harbor.analytical_rows import AnalyticalTraceRow
from harbor.analytical_tools import execute_tool
from harbor.assistant.tool_plugins.analyze_path.tool import analyze_path
from harbor.auth import Identity
from harbor.chat_contracts import HiddenTurn
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_records import IngestionSession
from harbor.evidence_files import write_payload
from harbor.ontology_contracts import (
    EndpointPair,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyDefinition,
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
UNCLEARED = "path-viewer"
LONG = "The harbour register records this entry in full. " * 45
NAMES = {
    "A": "Alpha",
    "B": "Bravo",
    "C": "Charlie",
    "F": "Foxtrot",
    "G": "Golf",
    "P": "Papa",
    "Z": "Zulu",
    "BULK1": "Bulk one",
    "BULK2": "Bulk two",
    **{f"S{i}": f"Chain stop {'abcdefg'[i]}" for i in range(7)},
}
LINK_EVIDENCE = {
    "EV-L1": "Link record one. " * 150,
    "EV-L2": "Link record two.",
    "EV-L3": "Link record three.",
    "EV-L4": "Link record four.",
}
UNAVAILABLE = (
    '{"data":{"error":"unavailable","message":"Reference is unavailable"},"references":[]}'
)
BULK_LINKS = text(
    """
    INSERT INTO ontology_links
        (id, source_id, target_id, type_id, type_version, version, payload, data_source_id)
    SELECT 'BULK-' || lpad(n::text, 5, '0'), 'BULK1', 'BULK2', 'knows', 1, 1,
        jsonb_build_object(
            'id', 'BULK-' || lpad(n::text, 5, '0'), 'type_id', 'knows', 'type_version', 1,
            'source_id', 'BULK1', 'target_id', 'BULK2', 'evidence_ids', jsonb_build_array('EV-L2'),
            'metadata', '{}'::jsonb, 'version', 1, 'data_source_id', 'T0001'),
        'T0001'
    FROM generate_series(1, :count) AS n
    """
)


def stored(settings: Settings, evidence_id: str, content: str) -> Evidence:
    return Evidence(
        id=evidence_id,
        title=f"Record {evidence_id}",
        kind="text",
        content=content,
        occurred_at="2024-01-01",
        sha256=sha256(content.encode()).hexdigest(),
        file_sha256=write_payload(settings.data_dir, content.encode()),
        data_source_id=SECRET_SOURCE if evidence_id == "EV-B" else "",
    )


def object_content(object_id: str) -> str:
    name = NAMES[object_id]
    return f"{name}: {LONG}" if object_id.startswith("S") else f"{name} is in the register."


def chain_content(step: int, index: int) -> str:
    return f"Chain link {'abcdef'[step - 1]} record {'xyz'[index - 1]}. {LONG}"


def link(link_id: str, source: str, target: str, evidence: list[str], kind: str = "knows") -> Any:
    return LinkRecord(
        id=link_id, type_id=kind, source_id=source, target_id=target, evidence_ids=evidence
    )


LINKS = [
    link("L-AB-1", "A", "B", ["EV-L4", "EV-L2", "EV-L3", "EV-L1"]),
    link("L-AB-2", "A", "B", ["EV-L1"]),
    link("L-BC", "B", "C", ["EV-L2"]),
    link("L-AZ", "A", "Z", ["EV-L3"]),
    link("L-ZC", "Z", "C", ["EV-L4"]),
    link("L-BF", "B", "F", ["EV-L1"]),
    link("L-PA", "P", "A", ["EV-L2"], kind="pays"),
    *(
        link(f"L-S{i}", f"S{i - 1}", f"S{i}", [f"EV-S{i}-{j}" for j in (3, 1, 2)])
        for i in range(1, 7)
    ),
]


async def seed_paths(
    settings: Settings, members: Mapping[str, org_fixture.HelperRole] | None = None
) -> None:
    # Given objects whose sources and link evidence are stored files, with B and its source in
    # seed-secret.
    evidence = [
        *(stored(settings, f"EV-{i}", object_content(i)) for i in NAMES),
        *(stored(settings, i, content) for i, content in LINK_EVIDENCE.items()),
        *(
            stored(settings, f"EV-S{step}-{index}", chain_content(step, index))
            for step in range(1, 7)
            for index in (1, 2, 3)
        ),
    ]
    by_id = {item.id: item for item in evidence}
    objects = []
    for object_id, name in NAMES.items():
        item = by_id[f"EV-{object_id}"]
        source = SourceReference(
            evidence_id=item.id,
            version=1,
            sha256=item.sha256,
            locator=item.locator,
            quote=item.content[:1400] if object_id.startswith("S") else name,
        )
        objects.append(
            ObjectRecord(
                id=object_id,
                type_id="person",
                name=name,
                source=source,
                name_source_id=SECRET_SOURCE if object_id == "B" else "",
            )
        )
    people_only = [EndpointPair(source="person", target="person")]
    workspace = Workspace(
        meta=WorkspaceMeta(title="Paths", description="Path analysis tests"),
        evidence=evidence,
        hypotheses=[],
        ontology=OntologySnapshot(
            object_types=[
                ObjectType(
                    id="person",
                    label="Person",
                    properties=[
                        PropertyDefinition.model_validate(
                            {"name": "nickname", "label": "Nickname", "kind": "text"}
                        )
                    ],
                )
            ],
            link_types=[
                LinkType(id="knows", label="Knows", allowed_pairs=people_only),
                LinkType(id="pays", label="Pays", directional=True, allowed_pairs=people_only),
            ],
            objects=objects,
            assertions=[],
            links=LINKS,
        ),
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for user_id, role in (
                members or {OWNER: "reviewer", UNCLEARED: "investigator"}
            ).items():
                await org_fixture.add_member(session, user_id, role)
            await org_fixture.register_source(session, "Secret", readers=(org_store.ROOT.id,))
            await save_workspace_with_ontology(session, workspace, Cause("test", "setup", "paths"))
    finally:
        await database.close()


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    await seed_paths(settings)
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
    database: Database, settings: Settings, user: str = OWNER, **fields: Any
) -> AnalyticalToolResult:
    async with database.sessions() as session:
        scope = await scope_for(session, settings, user)
        call = AnalyticalToolCall(tool="analyze_path", **fields)
        return await execute_tool(scope, call, analyze_path)


async def items(
    database: Database, settings: Settings, user: str = OWNER, **fields: Any
) -> list[AnalyticalToolResult]:
    async with database.sessions() as session:
        scope = await scope_for(session, settings, user)
        call = AnalyticalToolCall(tool="analyze_path", **fields)
        found, context = await analyze_path(scope, call)
        assert context is None
        return list(found)


def cited(item: AnalyticalToolResult) -> list[str]:
    return [r.evidence_id for r in item.references if isinstance(r, EvidenceReference)]


def brief(*ids: str) -> list[dict[str, str]]:
    return [{"id": i, "name": NAMES[i], "type_id": "person"} for i in ids]


async def test_a_found_path_lists_the_summary_each_link_and_common_neighbours(
    settings: Settings, database: Database
) -> None:
    # When a member who reads seed-secret asks how A connects to C with the defaults.
    found = await items(database, settings, object_id="A", other_object_id="C")

    # Then the summary comes first, citing both endpoints' sources.
    assert [item.data for item in found] == [
        {
            "status": "found",
            "hops": 2,
            "max_hops": 4,
            "follow_direction": False,
            "visited": 6,
            "graph_complete": True,
            "path": brief("A", "B", "C"),
            "common_count": 2,
            "common_truncated": False,
        },
        {"step": 1, "from_id": "A", "to_id": "B", "link_id": "L-AB-1", "type_id": "knows"},
        {"step": 2, "from_id": "B", "to_id": "C", "link_id": "L-BC", "type_id": "knows"},
        *brief("B", "Z"),
    ]
    assert [cited(item) for item in found] == [
        ["EV-A", "EV-C"],
        ["EV-L1", "EV-L2", "EV-L3", "EV-B"],
        ["EV-L2", "EV-C"],
        ["EV-B"],
        ["EV-Z"],
    ]
    # And link evidence is quoted from the stored text, at most 1,500 characters of it,
    # while object sources keep their stored quote.
    first = found[1].references[0]
    assert isinstance(first, EvidenceReference)
    assert first.quote == LINK_EVIDENCE["EV-L1"][:1500] and len(first.quote) == 1500
    source = found[1].references[-1]
    assert isinstance(source, EvidenceReference) and source.quote == "Bravo"
    assert all(r.id.startswith("evidence:") for item in found for r in item.references)

    # And the executed tool returns all of it on one page.
    data = (await run(database, settings, object_id="A", other_object_id="C")).data
    assert isinstance(data, dict)
    assert (data["total"], data["next_offset"], data["context"]) == (5, None, None)
    assert data["items"] == [item.data for item in found]


async def test_equal_length_paths_resolve_by_node_then_link_id_and_hash_identically(
    settings: Settings, database: Database
) -> None:
    # Given two two-hop paths A-B-C and A-Z-C, and two links between A and B.
    first = await run(database, settings, object_id="A", other_object_id="C")
    second = await run(database, settings, object_id="A", other_object_id="C")

    # Then the visit order (node id, then link id) picks B and L-AB-1 every time.
    assert first.model_dump_json() == second.model_dump_json()
    digest = sha256(first.model_dump_json().encode()).hexdigest()
    assert digest == sha256(second.model_dump_json().encode()).hexdigest()
    data = first.data
    assert isinstance(data, dict)
    assert [step["link_id"] for step in data["items"][1:3]] == ["L-AB-1", "L-BC"]
    back = (await run(database, settings, object_id="C", other_object_id="A")).data
    assert isinstance(back, dict)
    assert back["items"][0]["path"] == brief("C", "B", "A")
    assert [step["link_id"] for step in back["items"][1:3]] == ["L-BC", "L-AB-1"]


async def test_direction_is_ignored_by_default_and_followed_on_request(
    settings: Settings, database: Database
) -> None:
    # Given a directed link P pays A.
    loose = await items(database, settings, object_id="A", other_object_id="P")
    strict = await items(
        database, settings, object_id="A", other_object_id="P", follow_direction=True
    )

    # Then the default walks against the declared direction, and follow_direction does not.
    walked = loose[0].data
    assert isinstance(walked, dict) and walked["path"] == brief("A", "P")
    assert walked["follow_direction"] is False
    assert loose[1].data == {
        "step": 1,
        "from_id": "A",
        "to_id": "P",
        "link_id": "L-PA",
        "type_id": "pays",
    }
    summary = strict[0].data
    assert isinstance(summary, dict)
    assert (summary["status"], summary["path"], summary["hops"]) == ("no_path", [], None)
    assert summary["follow_direction"] is True


async def test_zero_hops_means_four(settings: Settings, database: Database) -> None:
    # Given a chain S0-S1-...-S6.
    four, five, six = [
        (await items(database, settings, object_id="S0", other_object_id=end, **hops))[0].data
        for end, hops in (("S4", {}), ("S5", {}), ("S6", {"max_hops": 6}))
    ]

    # Then an unset max_hops searches four links deep, and the limit is never read as absence.
    assert isinstance(four, dict) and isinstance(five, dict) and isinstance(six, dict)
    assert (four["status"], four["hops"], four["max_hops"]) == ("found", 4, 4)
    assert (five["status"], five["hops"], five["max_hops"]) == ("limit_reached", None, 4)
    assert (six["status"], six["hops"], six["max_hops"]) == ("found", 6, 6)


async def test_a_hidden_middle_object_forces_a_detour_or_no_path(
    settings: Settings, database: Database
) -> None:
    # Given B is hidden from a member who can't read seed-secret.
    detour = await run(database, settings, UNCLEARED, object_id="A", other_object_id="C")
    dead_end = await run(database, settings, UNCLEARED, object_id="A", other_object_id="F")

    # Then the path goes around B through Z, and F (reachable only through B) has no path.
    data = detour.data
    assert isinstance(data, dict)
    assert data["items"][0]["path"] == brief("A", "Z", "C")
    assert [step["link_id"] for step in data["items"][1:3]] == ["L-AZ", "L-ZC"]
    assert data["items"][3:] == brief("Z")
    blocked = dead_end.data
    assert isinstance(blocked, dict)
    assert (blocked["items"][0]["status"], blocked["items"][0]["path"]) == ("no_path", [])
    # And nothing about B reaches the output.
    for result in (detour, dead_end):
        dumped = result.model_dump_json()
        assert '"B"' not in dumped and "Bravo" not in dumped and "EV-B" not in dumped
        assert "L-AB" not in dumped and "L-BC" not in dumped and "L-BF" not in dumped


async def test_a_hidden_endpoint_and_an_unknown_id_give_identical_bytes(
    settings: Settings, database: Database
) -> None:
    hidden = await run(database, settings, UNCLEARED, object_id="A", other_object_id="B")
    hidden_first = await run(database, settings, UNCLEARED, object_id="B", other_object_id="A")
    unknown = await run(database, settings, UNCLEARED, object_id="A", other_object_id="NOPE")
    unknown_cleared = await run(database, settings, object_id="A", other_object_id="NOPE")

    assert {
        result.model_dump_json() for result in (hidden, hidden_first, unknown, unknown_cleared)
    } == {UNAVAILABLE}


IDS = "object_id and other_object_id are required and must differ"


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"object_id": "A", "other_object_id": "C", "max_hops": 7}, "max_hops must be 1-6"),
        ({"object_id": "A", "other_object_id": "C", "max_hops": 9}, "max_hops must be 1-6"),
        ({"object_id": "A"}, IDS),
        ({"other_object_id": "C"}, IDS),
        ({"object_id": "A", "other_object_id": "A"}, IDS),
        ({"object_id": "A", "other_object_id": "A", "max_hops": 9}, IDS),
    ],
)
async def test_bad_arguments_explain_themselves(
    settings: Settings, database: Database, fields: dict[str, Any], message: str
) -> None:
    result = await run(database, settings, **fields)

    assert result.data == {
        "items": [],
        "total": 0,
        "offset": 0,
        "next_offset": None,
        "context": {"error": "invalid_arguments", "message": message},
    }
    assert result.references == ()


async def test_an_incomplete_graph_is_never_reported_as_no_path(
    settings: Settings, database: Database
) -> None:
    # Given more links than the analysis reads (the first 5,000 by id are all bulk links).
    async with database.sessions.begin() as session:
        await session.execute(BULK_LINKS, {"count": 5001})

    # When a connected pair and an isolated pair are analysed.
    for target in ("C", "G"):
        summary = (await items(database, settings, object_id="A", other_object_id=target))[0].data

        # Then neither is reported as unconnected.
        assert isinstance(summary, dict)
        assert (summary["status"], summary["graph_complete"]) == ("limit_reached", False)
        assert summary["common_truncated"] is True


async def test_a_six_hop_path_with_long_evidence_pages_within_the_output_limit(
    settings: Settings, database: Database
) -> None:
    # Given a six-link chain whose links each cite three long evidence items.
    pages: list[dict[str, Any]] = []
    offset = 0
    while True:
        result = await run(
            database, settings, object_id="S0", other_object_id="S6", max_hops=6, offset=offset
        )
        # Then every page fits the tool limit and no page is refused.
        assert len(result.model_dump_json().encode()) <= MAX_OUTPUT_BYTES
        data = result.data
        assert isinstance(data, dict) and "error" not in data, data
        pages.append(data)
        if data["next_offset"] is None:
            break
        offset = data["next_offset"]

    # And the page is cut by size rather than refused, and the pages together cover everything.
    assert 1 < len(pages[0]["items"]) < min(PAGE_SIZE, pages[0]["total"]) == 7
    shown = [item for page in pages for item in page["items"]]
    assert shown[0]["path"] == brief(*(f"S{i}" for i in range(7)))
    assert [item["step"] for item in shown[1:]] == [1, 2, 3, 4, 5, 6]


def test_scripted_path_scenarios_call_only_when_analyze_path_is_offered(tmp_path: Path) -> None:
    connection = ScriptedConnection(tmp_path, OWNER, None)
    context = AnalyticalContext()
    offered = ("search_evidence", "analyze_path")
    expected = ['{"tool": "analyze_path", "object_id": "A", "other_object_id": "C"}']

    for scenario in ("path", "path_hidden"):
        question = f"QA:{scenario} A C"
        assert connection.calls(scenario, 0, context, question, offered) == expected
        assert connection.calls(scenario, 0, context, question, offered[:1]) == []
        assert connection.calls(scenario, 1, context, question, offered) == []
        assert connection.calls(scenario, 0, context, f"QA:{scenario}", offered) == []


async def ask(client: httpx.AsyncClient, question: str) -> tuple[str, str]:
    created = await client.post("/api/conversations", json={})
    url = f"/api/conversations/{created.json()['id']}"
    body = {"question": question, "selected_ids": [], "mode": "personal"}
    sent = await client.post(url + "/turns", json={**body, "request_id": str(uuid4())})
    assert sent.status_code == 202, sent.text
    return url, sent.json()["id"]


async def recorded(settings: Settings, run_id: str) -> dict[str, Any]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            row = await session.get(AnalyticalTraceRow, run_id)
            assert row is not None
            return json.loads(row.payload_json)
    finally:
        await database.close()


@pytest.mark.parametrize(
    ("question", "steps", "cites", "shown"),
    [
        ("QA:path A C", ["analyze_path"], True, True),
        ("QA:path_hidden A B", ["analyze_path"], False, False),
    ],
)
async def test_scripted_turns_cite_the_path_or_abstain(
    settings: Settings,
    tmp_path: Path,
    question: str,
    steps: list[str],
    cites: bool,
    shown: bool,
) -> None:
    # Given the scripted provider, and an investigator who cannot see B.
    log = tmp_path / "scripted.jsonl"
    overlay = tmp_path / "scripted.yml"
    overlay.write_text(
        (ROOT / "tests/qa_profiles/scripted.yml").read_text() + f"    config:\n      log: {log}\n",
        encoding="utf-8",
    )
    config = organisation(settings, assistant_profile_patch=None, assistant_profile_overlay=overlay)
    await seed_paths(config, {OWNER: "reviewer", INVESTIGATOR: "investigator"})
    async with people(config) as clients:
        investigator = clients["investigator"]

        # When the investigator asks.
        url, run_id = await ask(investigator, question)
        await run_worker(config, once=True)
        entry = (await investigator.get(url)).json()["turns"][-1]
        response = await investigator.get(url + f"/turns/{run_id}/trace")
    trace = await recorded(config, run_id)

    # Then the turn completes; it cites the path only when the tool ran and returned references.
    assert trace["outcome"] == "completed", trace
    assert [step["call"]["tool"] for step in trace["tools"]] == steps
    assert all(step["outcome"] == "completed" for step in trace["tools"])
    assert bool(trace["tools"] and trace["tools"][0]["reference_ids"]) is cites
    if shown:
        run = entry["run"]
        assert run["status"] == "completed", run
        result = run["analytical_result"]
        assert result["abstained"] is not cites
        assert bool(result["claims"]) is cites
    else:
        # And a turn whose step named B is the hidden-turn notice for the investigator (D-16).
        assert entry == HiddenTurn(id=run_id, sequence=1).model_dump(mode="json")
    # And its trace is not found for the investigator, who cannot see B.
    assert response.status_code == (200 if shown else 404), response.text
    assert response.json() == (trace if shown else {"detail": "Conversation turn not found"})
    logged = response.text + json.dumps(entry)
    assert "Bravo" not in logged and "EV-B" not in logged
