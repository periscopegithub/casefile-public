"""The compare_objects assistant tool: the two-object comparison as cited, paged tool items.

The viewer reads neither seed-secret nor seed-sensitive, so the records in them are absent from
the viewer's comparison; the owner reads both.
"""

import json
from collections.abc import AsyncIterator
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from qa_scripted_provider import ScriptedConnection
from sqlalchemy import Select, text
from sqlalchemy.ext.asyncio import AsyncSession
from test_organisation_ai import INVESTIGATOR, grant, organisation, people, turn
from type_change_support import SECRET_SOURCE

from harbor import object_comparison, org_store
from harbor.analytical_contracts import (
    AnalyticalContext,
    AnalyticalToolCall,
    AnalyticalToolResult,
    EvidenceReference,
)
from harbor.analytical_references import MAX_OUTPUT_BYTES, PAGE_SIZE
from harbor.analytical_tools import execute_tool
from harbor.assistant.tool_plugins.compare_objects.tool import compare_objects
from harbor.auth import Identity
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
    PropertyAssertion,
    PropertyDefinition,
    PropertyValue,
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
VIEWER = "compare-tool-viewer"
API = "/api/objects/compare"
LONG = "The harbour register records this entry in full. " * 45
TEXTS = {
    "EV-L": "Left is in the register.",
    "EV-R": "Right is in the register.",
    "EV-N1": "Bravo is in the register.",
    "EV-A1": "First register: Left lives in Leeds.",
    "EV-A2": "Second register: Leeds again, then York.",
    "EV-A3": "Third register: Leeds, rank 3.",
    "EV-A4": "Fourth register: Right, alias R, lives in Leeds.",
    "EV-D1": "Direct link record one. " * 80,
    "EV-D2": "Direct link record two.",
    "EV-D3": "Direct link record three.",
    "EV-D4": "Direct link record four.",
    "EV-H": "secret-compare-token: Leeds, a hidden person.",
    "EV-P": "sensitive-compare-token: Leeds.",
}
SENSITIVE_SOURCE = "seed-sensitive"
HIDDEN_IN = {"EV-H": SECRET_SOURCE, "EV-P": SENSITIVE_SOURCE}
# Everything only a reader of seed-secret or seed-sensitive may see.
WITHHELD = ("EV-H", "EV-P", "compare-token", "HIDDEN", "Hidden person", "D-H")
UNAVAILABLE = (
    '{"data":{"error":"unavailable","message":"Reference is unavailable"},"references":[]}'
)
IDS = "object_id and other_object_id are required and must differ"
CROWD = [f"DX{i:02}" for i in range(1, 13)]


def stored(settings: Settings, evidence_id: str, content: str) -> Evidence:
    return Evidence(
        id=evidence_id,
        title=f"Record {evidence_id}",
        kind="text",
        content=content,
        occurred_at="2024-01-01",
        sha256=sha256(content.encode()).hexdigest(),
        file_sha256=write_payload(settings.data_dir, content.encode()),
        data_source_id=HIDDEN_IN.get(evidence_id, ""),
    )


def source(evidence_id: str, quote: str, texts: dict[str, str]) -> SourceReference:
    content = texts[evidence_id]
    assert quote in content
    return SourceReference(
        evidence_id=evidence_id,
        version=1,
        sha256=sha256(content.encode()).hexdigest(),
        locator="lines 1-end",
        quote=quote,
    )


def prop(name: str, kind: str) -> PropertyDefinition:
    return PropertyDefinition.model_validate(
        {"name": name, "label": name.title(), "kind": kind, "nullable": True}
    )


def link(
    link_id: str, source_id: str, target_id: str, evidence: list[str], data_source_id: str = ""
) -> LinkRecord:
    return LinkRecord(
        id=link_id,
        type_id="knows",
        source_id=source_id,
        target_id=target_id,
        evidence_ids=evidence,
        data_source_id=data_source_id,
    )


def crowd_texts() -> dict[str, str]:
    # Twelve more direct links, each citing three long evidence items of its own.
    return {
        f"EV-{link_id}-{n}": f"Crowded link {link_id} record {n}. {LONG}"
        for link_id in CROWD
        for n in (1, 2, 3)
    }


async def seed(settings: Settings, crowded: bool = False) -> None:
    # Given two people with sources, assertions, shared neighbours and direct links, and
    # records in seed-secret or seed-sensitive, which only the root Team reads.
    texts = TEXTS | (crowd_texts() if crowded else {})

    def cited(evidence_id: str, quote: str) -> SourceReference:
        return source(evidence_id, quote, texts)

    def asserted(
        assertion_id: str,
        object_id: str,
        name: str,
        value: PropertyValue,
        evidence_id: str,
        quote: str,
    ) -> PropertyAssertion:
        return PropertyAssertion(
            id=assertion_id,
            object_id=object_id,
            property_name=name,
            value=value,
            source=cited(evidence_id, quote),
            data_source_id=HIDDEN_IN.get(evidence_id, ""),
        )

    objects = [
        ObjectRecord(
            id="L",
            type_id="person",
            name="Left",
            properties={"city": "Leeds", "note": None, "rank": 3},
            source=cited("EV-L", "Left"),
        ),
        ObjectRecord(
            id="R",
            type_id="person",
            name="Right",
            properties={"alias": "R", "city": "Leeds", "rank": 4},
            source=cited("EV-R", "Right"),
        ),
        ObjectRecord(
            id="HIDDEN",
            type_id="person",
            name="Hidden person",
            source=cited("EV-H", "a hidden person"),
            name_source_id=SECRET_SOURCE,
        ),
        ObjectRecord(id="N1", type_id="person", name="Bravo", source=cited("EV-N1", "Bravo")),
        ObjectRecord(id="N2", type_id="person", name="Alpha"),
        ObjectRecord(id="N3", type_id="person", name="Charlie"),
    ]
    assertions = [
        asserted("A-L-city-1", "L", "city", "Leeds", "EV-A1", "Leeds"),
        asserted("A-L-city-2", "L", "city", "Leeds", "EV-A2", "Leeds again"),
        asserted("A-L-city-3", "L", "city", "Leeds", "EV-A3", "Leeds, rank 3"),
        asserted("A-L-city-4", "L", "city", "York", "EV-A2", "then York"),
        asserted("A-L-city-H", "L", "city", "Leeds", "EV-H", "Leeds"),
        asserted("A-L-city-P", "L", "city", "Leeds", "EV-P", "Leeds"),
        asserted("A-L-rank-1", "L", "rank", 3, "EV-A3", "rank 3"),
        asserted("A-R-alias-1", "R", "alias", "R", "EV-A4", "alias R"),
        asserted("A-R-city-1", "R", "city", "Leeds", "EV-A4", "lives in Leeds"),
        asserted("A-R-city-2", "R", "city", "Leeds", "EV-A4", "Right, alias R, lives in Leeds"),
        asserted("A-R-city-3", "R", "city", "Leeds", "EV-A1", "Left lives in Leeds"),
    ]
    links = [
        link("D1", "L", "R", ["EV-D3", "EV-D1", "EV-D4", "EV-D2"]),
        link("D2", "R", "L", ["EV-D2"]),
        link("D-H", "L", "R", ["EV-H"], SECRET_SOURCE),
        link("LN1", "L", "N1", ["EV-A1"]),
        link("N1R", "N1", "R", ["EV-A1"]),
        link("N2L", "N2", "L", ["EV-A1"]),
        link("RN2", "R", "N2", ["EV-A1"]),
        link("LN3", "L", "N3", ["EV-A1"]),
        link("LH", "L", "HIDDEN", ["EV-A1"]),
        link("RH", "R", "HIDDEN", ["EV-A1"]),
        *(
            link(link_id, "L", "R", [f"EV-{link_id}-{n}" for n in (3, 1, 2)])
            for link_id in (CROWD if crowded else [])
        ),
    ]
    people_only = [EndpointPair(source="person", target="person")]
    workspace = Workspace(
        meta=WorkspaceMeta(title="Compare tool", description="compare_objects tool tests"),
        evidence=[stored(settings, i, content) for i, content in texts.items()],
        hypotheses=[],
        ontology=OntologySnapshot(
            object_types=[
                ObjectType(
                    id="person",
                    label="Person",
                    properties=[
                        prop("alias", "text"),
                        prop("city", "text"),
                        prop("note", "text"),
                        prop("rank", "integer"),
                    ],
                )
            ],
            link_types=[LinkType(id="knows", label="Knows", allowed_pairs=people_only)],
            objects=objects,
            assertions=assertions,
            links=links,
        ),
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, OWNER, "reviewer")
            await org_fixture.add_member(session, VIEWER, "investigator")
            for label in ("Secret", "Sensitive"):
                await org_fixture.register_source(session, label, readers=(org_store.ROOT.id,))
            await save_workspace_with_ontology(
                session, workspace, Cause("test", "setup", "compare-tool")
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
        call = AnalyticalToolCall(tool="compare_objects", **fields)
        return await execute_tool(scope, call, compare_objects)


async def items(
    database: Database, settings: Settings, user: str = VIEWER, **fields: Any
) -> list[AnalyticalToolResult]:
    async with database.sessions() as session:
        scope = await scope_for(session, settings, user)
        call = AnalyticalToolCall(tool="compare_objects", **fields)
        found, context = await compare_objects(scope, call)
        assert context is None
        return list(found)


def cited(item: AnalyticalToolResult) -> list[tuple[str, str]]:
    return [(r.evidence_id, r.quote) for r in item.references if isinstance(r, EvidenceReference)]


def pair(**fields: Any) -> dict[str, Any]:
    return {"object_id": "L", "other_object_id": "R", **fields}


async def test_the_comparison_becomes_a_header_property_rows_neighbours_and_direct_links(
    settings: Settings, database: Database
) -> None:
    # When a member who reads neither seed-secret nor seed-sensitive compares L with R.
    found = await items(database, settings, **pair())

    # Then the header comes first, then the rows by property name, then the objects linked to
    # both by name, then the direct links by id. L's primary city comes from seed-sensitive, so
    # this member sees L's latest readable city candidate instead: York.
    assert [item.data for item in found] == [
        {
            "left": {"id": "L", "name": "Left", "type_id": "person", "version": 1},
            "right": {"id": "R", "name": "Right", "type_id": "person", "version": 1},
            "links_truncated": False,
            "linked_truncated": False,
        },
        {
            "property": "alias",
            "classification": "right_only",
            "left": None,
            "right": {"value": "R", "other_values": 0},
        },
        {
            "property": "city",
            "classification": "different",
            "left": {"value": "York", "other_values": 1},
            "right": {"value": "Leeds", "other_values": 0},
        },
        {
            "property": "note",
            "classification": "left_only",
            "left": {"value": None, "other_values": 0},
            "right": None,
        },
        {
            "property": "rank",
            "classification": "different",
            "left": {"value": 3, "other_values": 0},
            "right": {"value": 4, "other_values": 0},
        },
        {"id": "N2", "name": "Alpha", "type_id": "person"},
        {"id": "N1", "name": "Bravo", "type_id": "person"},
        {"link_id": "D1", "type_id": "knows", "source_id": "L", "target_id": "R"},
        {"link_id": "D2", "type_id": "knows", "source_id": "R", "target_id": "L"},
    ]
    # And the header cites both objects' sources and each row at most two sources per side,
    # left first, quoted as stored; a value given only with its object (L's note, R's rank) is
    # a candidate citing the object's own source.
    assert [cited(item) for item in found[:5]] == [
        [("EV-L", "Left"), ("EV-R", "Right")],
        [("EV-A4", "alias R")],
        [
            ("EV-A2", "then York"),
            ("EV-A4", "lives in Leeds"),
            ("EV-A4", "Right, alias R, lives in Leeds"),
        ],
        [("EV-L", "Left")],
        [("EV-A3", "rank 3"), ("EV-R", "Right")],
    ]
    # And a neighbour cites only its own source, a direct link up to three of its evidence
    # items (sorted) quoted from the stored text, at most 1,500 characters of it.
    assert [cited(item) for item in found[5:7]] == [[], [("EV-N1", "Bravo")]]
    assert [[e for e, _ in cited(item)] for item in found[7:]] == [
        ["EV-D1", "EV-D2", "EV-D3"],
        ["EV-D2"],
    ]
    first = found[7].references[0]
    assert isinstance(first, EvidenceReference)
    assert first.quote == TEXTS["EV-D1"][:1500] and len(first.quote) == 1500
    assert all(r.id.startswith("evidence:") for item in found for r in item.references)
    assert not any("source_unavailable" in json.dumps(item.data) for item in found)

    # And the executed tool returns all of it on one page, with nothing withheld in it.
    result = await run(database, settings, **pair())
    data = result.data
    assert isinstance(data, dict)
    assert (data["total"], data["offset"], data["next_offset"], data["context"]) == (
        9,
        0,
        None,
        None,
    )
    assert data["items"] == [item.data for item in found]
    dumped = result.model_dump_json()
    assert [token for token in WITHHELD if token in dumped] == []


async def test_a_holder_of_both_markings_sees_the_hidden_records_too(
    settings: Settings, database: Database
) -> None:
    found = await items(database, settings, OWNER, **pair())

    assert found[0].data == {
        "left": {"id": "L", "name": "Left", "type_id": "person", "version": 1},
        "right": {"id": "R", "name": "Right", "type_id": "person", "version": 1},
        "links_truncated": False,
        "linked_truncated": False,
    }
    city = found[2]
    assert city.data == {
        "property": "city",
        "classification": "same",
        "left": {"value": "Leeds", "other_values": 1},
        "right": {"value": "Leeds", "other_values": 0},
    }
    assert [e for e, _ in cited(city)][:2] == ["EV-A1", "EV-A2"]
    assert [item.data for item in found[5:]] == [
        {"id": "N2", "name": "Alpha", "type_id": "person"},
        {"id": "N1", "name": "Bravo", "type_id": "person"},
        {"id": "HIDDEN", "name": "Hidden person", "type_id": "person"},
        {"link_id": "D-H", "type_id": "knows", "source_id": "L", "target_id": "R"},
        {"link_id": "D1", "type_id": "knows", "source_id": "L", "target_id": "R"},
        {"link_id": "D2", "type_id": "knows", "source_id": "R", "target_id": "L"},
    ]


async def test_the_tool_shows_the_same_comparison_as_the_route(
    settings: Settings, database: Database
) -> None:
    # Given the graph's Compare request for the same pair, as the same viewer.
    async with user_client(settings, VIEWER) as viewer:
        response = await viewer.post(API, json={"left_id": "L", "right_id": "R"})
    assert response.status_code == 200, response.text
    body = response.json()

    found = await items(database, settings, **pair())

    # Then the header, every row's values and classification, the neighbours and the direct
    # links match the route's.
    header = found[0].data
    assert header == {
        "left": {k: body["left"][k] for k in ("id", "name", "type_id", "version")},
        "right": {k: body["right"][k] for k in ("id", "name", "type_id", "version")},
        "links_truncated": body["links_truncated"],
        "linked_truncated": body["linked_truncated"],
    }
    rows = found[1 : 1 + len(body["rows"])]

    def side(cell: dict[str, Any] | None) -> dict[str, Any] | None:
        return None if cell is None else {k: cell[k] for k in ("value", "other_values")}

    assert [item.data for item in rows] == [
        {
            "property": row["property"],
            "classification": row["classification"],
            "left": side(row["left"]),
            "right": side(row["right"]),
        }
        for row in body["rows"]
    ]
    # And each row cites the route's first two sources per side, left then right.
    for item, row in zip(rows, body["rows"], strict=True):
        expected = [
            (s["evidence_id"], s["quote"])
            for cell in (row["left"], row["right"])
            if cell is not None
            for s in cell["sources"][:2]
        ]
        assert cited(item) == list(dict.fromkeys(expected))
    rest = found[1 + len(body["rows"]) :]
    assert [item.data for item in rest] == [
        *({k: n[k] for k in ("id", "name", "type_id")} for n in body["linked_to_both"]),
        *(
            {
                "link_id": d["id"],
                "type_id": d["type_id"],
                "source_id": d["source_id"],
                "target_id": d["target_id"],
            }
            for d in body["direct_links"]
        ),
    ]


async def test_the_same_call_hashes_identically(settings: Settings, database: Database) -> None:
    first = await run(database, settings, **pair())
    second = await run(database, settings, **pair())

    assert first.model_dump_json() == second.model_dump_json()
    digest = sha256(first.model_dump_json().encode()).hexdigest()
    assert digest == sha256(second.model_dump_json().encode()).hexdigest()


async def test_a_hidden_object_and_an_unknown_id_give_identical_bytes(
    settings: Settings, database: Database
) -> None:
    hidden = await run(database, settings, object_id="L", other_object_id="HIDDEN")
    hidden_first = await run(database, settings, object_id="HIDDEN", other_object_id="R")
    unknown = await run(database, settings, object_id="L", other_object_id="NOPE")
    unknown_cleared = await run(database, settings, OWNER, object_id="NOPE", other_object_id="R")

    assert {
        result.model_dump_json() for result in (hidden, hidden_first, unknown, unknown_cleared)
    } == {UNAVAILABLE}


@pytest.mark.parametrize(
    "fields",
    [
        {"object_id": "L"},
        {"other_object_id": "R"},
        {"object_id": "L", "other_object_id": "L"},
        {"object_id": "HIDDEN", "other_object_id": "HIDDEN"},
        {},
    ],
)
async def test_a_missing_or_repeated_id_explains_itself(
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


async def test_a_slow_comparison_reports_a_timeout(
    settings: Settings, database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given link reads that take longer than the statement timeout.
    links_of = object_comparison.links_of

    def slow(*args: Any, **kwargs: Any) -> Select[Any]:
        return links_of(*args, **kwargs).where(text("(SELECT true FROM pg_sleep(0.2))"))

    monkeypatch.setattr(object_comparison, "links_of", slow)
    monkeypatch.setattr(object_comparison, "STATEMENT_TIMEOUT", "20ms")

    result = await run(database, settings, **pair())

    # Then the step says so plainly and returns nothing.
    assert result.data == {
        "items": [],
        "total": 0,
        "offset": 0,
        "next_offset": None,
        "context": {"error": "query_timeout", "message": "Comparison took too long"},
    }


async def test_an_unreadable_evidence_file_skips_only_its_own_references(
    settings: Settings, database: Database
) -> None:
    # Given the stored files behind R's own source and one of L's city sources are gone.
    for evidence_id in ("EV-R", "EV-A2"):
        digest = sha256(TEXTS[evidence_id].encode()).hexdigest()
        (settings.data_dir / "evidence" / digest).unlink()

    found = await items(database, settings, **pair())

    # Then only those references are skipped, and only their items say a source is unavailable:
    # the header, L's city York (EV-A2) and R's rank, which cites R's own source.
    header, city = found[0], found[2]
    assert isinstance(header.data, dict) and header.data["source_unavailable"] is True
    assert cited(header) == [("EV-L", "Left")]
    assert isinstance(city.data, dict) and city.data["source_unavailable"] is True
    assert cited(city) == [
        ("EV-A4", "lives in Leeds"),
        ("EV-A4", "Right, alias R, lives in Leeds"),
    ]
    flagged = [i for i, item in enumerate(found) if "source_unavailable" in json.dumps(item.data)]
    assert flagged == [0, 2, 4]
    assert cited(found[4]) == [("EV-A3", "rank 3")]
    # And the call as a whole still completes.
    data = (await run(database, settings, **pair())).data
    assert isinstance(data, dict) and data["total"] == 9 and data["context"] is None


async def test_many_long_direct_links_page_within_the_output_limit(settings: Settings) -> None:
    # Given fourteen direct links between L and R, twelve citing three long evidence items each.
    await seed(settings, crowded=True)
    database = Database(settings)
    pages: list[dict[str, Any]] = []
    try:
        offset = 0
        while True:
            result = await run(database, settings, **pair(offset=offset))
            # Then every page fits the tool limit and no page is refused.
            assert len(result.model_dump_json().encode()) <= MAX_OUTPUT_BYTES
            data = result.data
            assert isinstance(data, dict) and "error" not in data, data
            pages.append(data)
            if data["next_offset"] is None:
                break
            offset = data["next_offset"]
    finally:
        await database.close()

    # And pages are cut by size rather than refused, and together they cover every item.
    assert 1 < len(pages[0]["items"]) <= PAGE_SIZE < pages[0]["total"] == 21
    assert any(len(page["items"]) < PAGE_SIZE and page["next_offset"] for page in pages)
    shown = [item for page in pages for item in page["items"]]
    assert len(shown) == 21
    assert [item["link_id"] for item in shown if "link_id" in item] == ["D1", "D2", *CROWD]


def test_scripted_compare_scenarios_call_only_when_compare_objects_is_offered(
    tmp_path: Path,
) -> None:
    connection = ScriptedConnection(tmp_path, OWNER, None)
    context = AnalyticalContext()
    offered = ("search_evidence", "compare_objects")
    pairs = {
        "QA:compare L R": '{"tool": "compare_objects", "object_id": "L", "other_object_id": "R"}',
        "QA:compare_same L": (
            '{"tool": "compare_objects", "object_id": "L", "other_object_id": "L"}'
        ),
    }

    for question, expected in pairs.items():
        scenario = question.split()[0].removeprefix("QA:")
        assert connection.calls(scenario, 0, context, question, offered) == [expected]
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


@pytest.mark.parametrize(
    ("question", "steps", "cites"),
    [
        ("QA:compare L R", ["compare_objects"], True),
        ("QA:compare_same L", ["compare_objects"], False),
    ],
)
async def test_scripted_turns_cite_the_comparison_or_abstain(
    settings: Settings,
    tmp_path: Path,
    question: str,
    steps: list[str],
    cites: bool,
) -> None:
    # Given the scripted provider, and an investigator who reads neither hidden source.
    log = tmp_path / "scripted.jsonl"
    overlay = tmp_path / "scripted.yml"
    overlay.write_text(
        (ROOT / "tests/qa_profiles/scripted.yml").read_text() + f"    config:\n      log: {log}\n",
        encoding="utf-8",
    )
    config = organisation(settings, assistant_profile_patch=None, assistant_profile_overlay=overlay)
    await seed(config)
    async with people(config) as clients:
        await grant(config, INVESTIGATOR, "investigator")
        investigator = clients["investigator"]

        # When the investigator asks.
        url, run_id = await ask(investigator, question)
        await run_worker(config, once=True)
        run = await turn(investigator, url)
        trace = (await investigator.get(url + f"/turns/{run_id}/trace")).json()

    # Then the turn completes; it cites the comparison only when the tool ran and returned
    # references, and a repeated id is a completed step with nothing to cite.
    assert run["status"] == "completed", run
    assert [step["call"]["tool"] for step in trace["tools"]] == steps
    assert all(step["outcome"] == "completed" for step in trace["tools"])
    assert bool(trace["tools"] and trace["tools"][0]["reference_ids"]) is cites
    result = run["analytical_result"]
    assert result["abstained"] is not cites
    assert bool(result["claims"]) is cites
    logged = json.dumps(trace) + json.dumps(run)
    assert [token for token in WITHHELD if token in logged] == []
