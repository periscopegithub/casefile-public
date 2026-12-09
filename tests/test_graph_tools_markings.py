"""Graph tool traces name objects by id, so a turn closes once its reader cannot see one of them.

The turn is judged by the evidence it retrieved and by the object ids that analyze_path,
compare_objects and suggest_graph_view recorded in its trace; the trace route checks both.
A graph tool's retrieval also includes the evidence that decides whether each link and object
it names is visible, cited or not, on every page it returns, so moving any of it later into a
source the reader can't read hides the turn.
"""

from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from marking_seed import CANARY, CANARY_TEXT, Canary, plant_canary
from object_set_seed import user_client
from sqlalchemy.ext.asyncio import AsyncSession
from test_analyze_path_tool import items as path_items
from test_analyze_path_tool import recorded, seed_paths
from test_analyze_path_tool import run as path_tool
from test_analyze_path_tool import stored as stored_evidence
from test_compare_objects_tool import TEXTS as COMPARED_TEXTS
from test_compare_objects_tool import VIEWER
from test_compare_objects_tool import items as compare_items
from test_compare_objects_tool import run as compare_tool
from test_compare_objects_tool import seed as seed_comparison
from test_marking_assistant import NOT_FOUND, clearance, personal_turn, retrieved
from test_organisation_ai import INVESTIGATOR as ASKER
from test_organisation_ai import grant, organisation, people
from type_change_support import SECRET_SOURCE

from harbor import object_comparison, org_store
from harbor.analytical_contracts import AnalyticalToolCall, AnalyticalToolTrace
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.evidence_files import write_payload
from harbor.object_comparison_contracts import ComparisonRequest
from harbor.ontology_contracts import LinkRecord, ObjectRecord, SourceReference
from harbor.ontology_rows import ObjectRow
from harbor.ontology_writes import Cause, add_links, create_objects, delete_records
from harbor.schemas import Evidence
from harbor.source_policy import visibility_for
from harbor.store import load_workspace, save_workspace
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
ROOT = Path(__file__).parents[1]
SCRIPTED = ROOT / "tests/qa_profiles/scripted.yml"
BASE = "/api/conversations"
TOOLS = ("analyze_path", "compare_objects", "suggest_graph_view")
QUESTIONS = {
    "analyze_path": "QA:path {visible} {named}",
    "compare_objects": "QA:compare {named} {visible}",
    "suggest_graph_view": "QA:view {visible} {named}",
}
GONE = "GONE-OBJ"
WITHHELD = (CANARY, CANARY_TEXT, "CANARY-OBJ", "Canary 7f3e")
NOTICE = "This turn is no longer available."


def notice(turn: str) -> dict[str, Any]:
    return {"id": turn, "sequence": 1, "hidden": True, "notice": NOTICE}


@pytest.fixture
async def canary(client: httpx.AsyncClient, settings: Settings) -> Canary:
    return await plant_canary(client, settings)


def naming(tool: str, visible: str, named: str) -> AnalyticalToolTrace:
    """One completed step that named both objects; each tool keeps the named id in another field."""
    fields: dict[str, Any] = {
        "analyze_path": {"object_id": visible, "other_object_id": named},
        "compare_objects": {"object_id": named, "other_object_id": visible},
        "suggest_graph_view": {"object_ids": (visible, named)},
    }[tool]
    return AnalyticalToolTrace(
        sequence=1,
        call=AnalyticalToolCall(tool=tool, **fields),
        output_sha256="0" * 64,
        reference_ids=(),
    )


async def change(settings: Settings, task: Any) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await task(session)
    finally:
        await database.close()


async def other_source(settings: Settings) -> None:
    """A second source in use that nothing cites, so a reader of seed-canary is still judged."""

    async def plant(session: AsyncSession) -> None:
        other = await org_fixture.register_source(session, "Other", readers=(org_store.ROOT.id,))
        workspace = await load_workspace(session, locked=True, ontology=False)
        content = "An unrelated note about the harbour office."
        evidence = Evidence(
            id="EV-OTHER",
            title="Other note",
            kind="text",
            content=content,
            occurred_at="2024-01-03",
            sha256=sha256(content.encode()).hexdigest(),
            file_sha256=write_payload(settings.data_dir, content.encode()),
            data_source_id=other,
        )
        await save_workspace(
            session, workspace.model_copy(update={"evidence": [*workspace.evidence, evidence]})
        )

    await change(settings, plant)


async def unsourced_copy(settings: Settings, like: str) -> None:
    async def plant(session: AsyncSession) -> None:
        row = await session.get(ObjectRow, like)
        assert row is not None
        record = ObjectRecord.model_validate(row.payload).model_copy(
            update={
                "id": GONE,
                "name": "Gone object",
                "source": None,
                "name_source_id": "",
                "property_sources": {},
                "pinned": {},
            }
        )
        await create_objects(session, [record], Cause("test", "setup", GONE))

    await change(settings, plant)


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_trace_naming_an_object_closes_once_the_asker_loses_its_marking(
    settings: Settings, canary: Canary, tool: str
) -> None:
    # Given an asker whose Team reads X's source but not another source in use, so a source
    # policy judges them, and a turn whose one step named X beside a visible object and retrieved
    # nothing.
    await other_source(settings)
    config = organisation(settings)
    await grant(config, ASKER, "investigator")
    await clearance(settings, "grant", ASKER)
    step = naming(tool, canary.host_object_id, canary.object_id)
    async with people(config) as clients:
        asker = clients["investigator"]
        conversation = (await asker.post(BASE, json={})).json()["id"]
        turn = await personal_turn(settings, conversation, ASKER, step, retrieved=[])
        url = f"{BASE}/{conversation}/turns/{turn}/trace"

        # When the asker reads the trace while X is visible, and again after losing X's source.
        shown = await asker.get(url)
        await clearance(settings, "revoke", ASKER)
        hidden = await asker.get(url)
        detail = await asker.get(f"{BASE}/{conversation}")

    # Then the trace is shown, and afterwards it is not found, with the generic message.
    assert shown.status_code == 200, shown.text
    assert AnalyticalToolCall.model_validate(shown.json()["tools"][0]["call"]) == step.call
    assert hidden.status_code == 404, hidden.text
    assert hidden.json() == NOT_FOUND
    # And the turn closes too, though it retrieved nothing hidden: it keeps its place as the
    # notice alone, as its trace names X.
    assert detail.status_code == 200, detail.text
    assert detail.json()["turns"] == [notice(turn)]


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_turn_that_retrieved_the_object_s_source_is_hidden_and_still_counted(
    settings: Settings, canary: Canary, tool: str
) -> None:
    # Given the scripted provider with the graph tools, and an asker whose Team reads X's source.
    config = organisation(
        settings, assistant_profile_patch=None, assistant_profile_overlay=SCRIPTED
    )
    await grant(config, ASKER, "investigator")
    await clearance(settings, "grant", ASKER)
    question = QUESTIONS[tool].format(visible=canary.host_object_id, named=canary.object_id)
    async with people(config) as clients:
        asker = clients["investigator"]
        url = f"{BASE}/{(await asker.post(BASE, json={})).json()['id']}"

        # When the asker's turn has the tool name X, and the asker then loses X's source.
        body = {"question": question, "selected_ids": [], "mode": "personal"}
        sent = await asker.post(f"{url}/turns", json={**body, "request_id": str(uuid4())})
        assert sent.status_code == 202, sent.text
        turn = sent.json()["id"]
        await run_worker(config, once=True)
        before = (await asker.get(url)).json()
        trace = await asker.get(f"{url}/turns/{turn}/trace")
        await clearance(settings, "revoke", ASKER)
        after = await asker.get(url)
        closed = await asker.get(f"{url}/turns/{turn}/trace")

    # Then, while X was readable, the step named X and cited X's source, which joined the turn's
    # lineage.
    assert [t["run"]["status"] for t in before["turns"]] == ["completed"], before
    assert trace.status_code == 200, trace.text
    [step] = trace.json()["tools"]
    assert (step["call"]["tool"], step["outcome"]) == (tool, "completed")
    assert canary.object_id in str(step["call"]) and step["reference_ids"]
    assert CANARY in (await retrieved(settings, turn) or [])
    # And afterwards the conversation shows only the notice in the turn's place and still counts
    # it, and the trace is gone.
    assert after.status_code == 200, after.text
    assert (after.json()["turns"], after.json()["last_sequence"]) == ([notice(turn)], 1)
    assert closed.status_code == 404, closed.text
    assert closed.json() == NOT_FOUND
    for response in (after, closed):
        assert [t for t in WITHHELD if t.lower() in response.text.lower()] == []


@pytest.mark.parametrize("tool", TOOLS)
async def test_an_id_that_no_longer_exists_reads_as_hidden_only_under_a_marking_policy(
    settings: Settings, canary: Canary, tool: str
) -> None:
    # Given an asker who can't read X's source, so a source policy judges them, an object G they
    # can see, and two turns whose steps named X and G beside a visible object.
    await unsourced_copy(settings, canary.host_object_id)
    config = organisation(settings)
    await grant(config, ASKER, "investigator")
    async with people(config) as clients:
        asker = clients["investigator"]
        traces: list[str] = []
        for named in (canary.object_id, GONE):
            conversation = (await asker.post(BASE, json={})).json()["id"]
            step = naming(tool, canary.host_object_id, named)
            turn = await personal_turn(settings, conversation, ASKER, step, retrieved=[])
            traces.append(f"{BASE}/{conversation}/turns/{turn}/trace")
        before = await asker.get(traces[1])

        # When G is deleted, and the asker reads both traces under the policy, then reading
        # every source in use.
        await change(
            settings,
            lambda session: delete_records(session, "object", [GONE], Cause("test", "setup", GONE)),
        )
        judged = [await asker.get(url) for url in traces]
        await clearance(settings, "grant", ASKER)
        unjudged = [await asker.get(url) for url in traces]

    # Then G's trace was shown while G existed.
    assert before.status_code == 200, before.text
    # And under the policy an id that no longer exists gives the same 404 as a hidden one.
    assert [(r.status_code, r.json()) for r in judged] == [(404, NOT_FOUND)] * 2
    assert judged[0].content == judged[1].content
    # And a reader of every source in use is not judged by object ids: both traces are shown.
    assert [r.status_code for r in unjudged] == [200, 200], [r.text for r in unjudged]


@pytest.mark.parametrize("tool", ["inspect_object", "case_timeline"])
async def test_older_tools_that_name_an_object_keep_their_traces(
    settings: Settings, canary: Canary, tool: str
) -> None:
    # Given an asker judged by a source policy, and a turn whose older tool named an id that
    # does not exist; that tool cites the object's source, so a hidden object hides it already.
    config = organisation(settings)
    await grant(config, ASKER, "investigator")
    async with people(config) as clients:
        asker = clients["investigator"]
        conversation = (await asker.post(BASE, json={})).json()["id"]
        step = AnalyticalToolTrace(
            sequence=1,
            call=AnalyticalToolCall(tool=tool, object_id=GONE),
            output_sha256="0" * 64,
            reference_ids=(),
        )
        turn = await personal_turn(settings, conversation, ASKER, step, retrieved=[])

        # When the asker reads that turn's trace.
        response = await asker.get(f"{BASE}/{conversation}/turns/{turn}/trace")

    # Then the object-id check, which covers only the graph tools, leaves it shown.
    assert response.status_code == 200, response.text


# sha256 of each tool's output and of the encoded output the model read: analyze_path's from
# before lineage, compare_objects' (and the route's) from when values became per reader.
OUTPUT_SHA256 = {
    "analyze_path": (
        "17b5f39ee5e4e2f3bb411505a409abd75677fcce7ead23b8c7d53b12a57d8742",
        "4849869070e261110e6db13980de0466281d90b33e6025e1723e98167dba7718",
    ),
    "compare_objects": (
        "b1a7658ae2e90ed31055ffa8f7f9dce7969ada89195138569e8a4ef7f189bea1",
        "4be260693cc46e0d7aa43abc1b7307339891f4e6c30c94eef32de1f3679edcb4",
    ),
}
COMPARE_ROUTE_SHA256 = "1d98536b630e8e6f5e99f1f27b65709b7f11338d03ba86896a11d4659d28a439"


def scripted(settings: Settings) -> Settings:
    return organisation(settings, assistant_profile_patch=None, assistant_profile_overlay=SCRIPTED)


async def seeded(settings: Settings, tool: str) -> None:
    """The tool's seed, with the asker a member who can see both objects the tool is asked about.

    In the path seed the asker's Team also reads seed-secret, so it reads every source in use and
    nothing judges them until a later source; in the comparison seed it reads neither seed-secret
    nor seed-sensitive.
    """
    if tool == "analyze_path":
        await seed_paths(settings)
        await grant(settings, ASKER, "investigator")
        await change(settings, read_secret)
        return
    await seed_comparison(settings)
    await grant(settings, ASKER, "investigator")


async def read_secret(session: AsyncSession) -> None:
    await org_fixture.grant_source(
        session, await org_fixture.team_of(session, ASKER), SECRET_SOURCE
    )


async def plant_link(settings: Settings, record: LinkRecord, *new: Evidence) -> None:
    async def plant(session: AsyncSession) -> None:
        workspace = await load_workspace(session, locked=True, ontology=False)
        await save_workspace(
            session, workspace.model_copy(update={"evidence": [*workspace.evidence, *new]})
        )
        await add_links(session, [record], Cause("test", "setup", record.id))

    await change(settings, plant)


async def hide_later(settings: Settings, evidence_id: str) -> None:
    async def plant(session: AsyncSession) -> None:
        late = await org_fixture.register_source(session, "Late", readers=(org_store.ROOT.id,))
        await org_fixture.move_to_source(session, "evidence", [evidence_id], late)

    await change(settings, plant)


async def asked(settings: Settings, asker: httpx.AsyncClient, question: str) -> tuple[str, str]:
    url = f"{BASE}/{(await asker.post(BASE, json={})).json()['id']}"
    body = {"question": question, "selected_ids": [], "mode": "personal"}
    sent = await asker.post(f"{url}/turns", json={**body, "request_id": str(uuid4())})
    assert sent.status_code == 202, sent.text
    await run_worker(settings, once=True)
    return url, sent.json()["id"]


async def shown_then_hidden(
    settings: Settings, asker: httpx.AsyncClient, question: str, uncited: str
) -> tuple[str, httpx.Response, httpx.Response]:
    """Ask, check the completed turn never cited `uncited`, hide it, and read the turn again."""
    url, turn = await asked(settings, asker, question)
    before = await asker.get(url)
    assert [t["run"]["status"] for t in before.json()["turns"]] == ["completed"], before.text
    assert before.json()["turns"][0]["run"]["analytical_result"]["claims"], before.text
    assert uncited not in before.text
    await hide_later(settings, uncited)
    return turn, await asker.get(url), await asker.get(f"{url}/turns/{turn}/trace")


def assert_hidden(turn: str, after: httpx.Response, closed: httpx.Response) -> None:
    assert after.status_code == 200, after.text
    assert (after.json()["turns"], after.json()["last_sequence"]) == ([notice(turn)], 1)
    assert closed.status_code == 404, closed.text
    assert closed.json() == NOT_FOUND


@pytest.mark.parametrize("uncited", ["EV-L4", "EV-LS"])
async def test_a_path_turn_closes_once_uncited_evidence_of_a_link_it_names_is_marked(
    settings: Settings, uncited: str
) -> None:
    # Given the scripted graph tools and an asker who can see A and B. The path A-B takes the
    # first link by id: L-AB-1, citing three of its four evidence items (EV-L4 is not cited), or
    # with EV-LS, L-AB-0, citing EV-L2 while its own source is EV-LS.
    config = scripted(settings)
    await seeded(config, "analyze_path")
    if uncited == "EV-LS":
        evidence = stored_evidence(config, "EV-LS", "A ledger names Alpha beside Bravo.")
        source = SourceReference(
            evidence_id="EV-LS",
            version=1,
            sha256=evidence.sha256,
            locator=evidence.locator,
            quote="Alpha beside Bravo",
        )
        record = LinkRecord(
            id="L-AB-0",
            type_id="knows",
            source_id="A",
            target_id="B",
            evidence_ids=["EV-L2"],
            source=source,
        )
        await plant_link(config, record, evidence)
    async with people(config) as clients:
        # When the asker's path turn names that link, and its uncited evidence is hidden later.
        turn, after, closed = await shown_then_hidden(
            config, clients["investigator"], "QA:path A B", uncited
        )

    # Then only the notice keeps the turn's place, it is still counted, and its trace is not
    # found, because the uncited evidence joined the turn's lineage.
    assert_hidden(turn, after, closed)
    assert uncited in (await retrieved(config, turn) or [])


@pytest.mark.parametrize("uncited", ["EV-D4", "EV-R", "EV-N1"])
async def test_a_comparison_turn_closes_once_an_uncited_record_it_names_is_marked(
    settings: Settings, uncited: str
) -> None:
    # Given the scripted graph tools, and the comparison of L and R, in which the direct link D1
    # cites three of its four evidence items (EV-D4 is not cited), or in which the stored file
    # behind R's source (EV-R) or neighbour N1's source (EV-N1) is gone, so it is not cited.
    config = scripted(settings)
    await seeded(config, "compare_objects")
    if uncited != "EV-D4":
        digest = sha256(COMPARED_TEXTS[uncited].encode()).hexdigest()
        (config.data_dir / "evidence" / digest).unlink()
    async with people(config) as clients:
        # When the asker's comparison names that record, and the uncited evidence is hidden.
        turn, after, closed = await shown_then_hidden(
            config, clients["investigator"], "QA:compare L R", uncited
        )

    # Then only the notice keeps the turn's place, it is still counted, and its trace is not
    # found, because the uncited evidence joined the turn's lineage.
    assert_hidden(turn, after, closed)
    assert uncited in (await retrieved(config, turn) or [])


@pytest.mark.parametrize(
    ("tool", "question", "ends"),
    [
        ("analyze_path", "QA:path A C", ("A", "Z")),
        ("compare_objects", "QA:compare L R", ("N2", "L")),
    ],
)
async def test_the_links_behind_a_shared_neighbour_join_the_turn_s_lineage(
    settings: Settings, tool: str, question: str, ends: tuple[str, str]
) -> None:
    # Given a shared neighbour (Z of A and C, N2 of L and R) with one more link to an endpoint,
    # whose evidence EV-X nothing else cites.
    config = scripted(settings)
    await seeded(config, tool)
    evidence = stored_evidence(config, "EV-X", "A shared office record.")
    record = LinkRecord(
        id="LINK-X", type_id="knows", source_id=ends[0], target_id=ends[1], evidence_ids=["EV-X"]
    )
    await plant_link(config, record, evidence)
    async with people(config) as clients:
        # When the asker's turn names that neighbour, and EV-X is hidden later.
        turn, after, closed = await shown_then_hidden(
            config, clients["investigator"], question, "EV-X"
        )

    # Then the turn closes, because EV-X joined its lineage.
    assert_hidden(turn, after, closed)
    assert "EV-X" in (await retrieved(config, turn) or [])


@pytest.mark.parametrize(
    ("tool", "uncited"), [("analyze_path", "EV-L4"), ("compare_objects", "EV-D4")]
)
async def test_lineage_never_changes_a_tool_s_output_its_hash_or_its_encoding(
    settings: Settings, tool: str, uncited: str
) -> None:
    # Given each tool's seed, asked about A and C or about L and R.
    config = scripted(settings)
    await seeded(config, tool)
    database = Database(config)
    try:
        # When the tool runs directly, and in a scripted turn.
        if tool == "analyze_path":
            result = await path_tool(database, config, object_id="A", other_object_id="C")
        else:
            result = await compare_tool(database, config, object_id="L", other_object_id="R")
    finally:
        await database.close()
    question = "QA:path A C" if tool == "analyze_path" else "QA:compare L R"
    async with people(config) as clients:
        _, turn = await asked(config, clients["investigator"], question)
    [step] = (await recorded(config, turn))["tools"]

    # Then the output, and the encoded output whose hash the trace records, are the pinned
    # bytes, which lineage never changes.
    dumped = result.model_dump_json()
    assert (sha256(dumped.encode()).hexdigest(), step["output_sha256"]) == OUTPUT_SHA256[tool]
    # And lineage stays out of every dump, yet holds the uncited evidence and joins the turn's.
    stripped = result.model_copy(update={"lineage": ()})
    assert uncited in result.lineage
    assert "lineage" not in dumped and uncited not in dumped
    assert dumped == stripped.model_dump_json()
    assert result.model_dump() == stripped.model_dump()
    assert result.model_dump(mode="json") == stripped.model_dump(mode="json")
    assert uncited in (await retrieved(config, turn) or [])


async def test_the_compare_route_json_is_unchanged_by_neighbour_lineage(
    settings: Settings,
) -> None:
    # Given the comparison seed, seen by a member who reads neither hidden source.
    await seed_comparison(settings)

    # When the graph's Compare request is made, and the same comparison is read in process.
    async with user_client(settings, VIEWER) as viewer:
        response = await viewer.post("/api/objects/compare", json={"left_id": "L", "right_id": "R"})
    database = Database(settings)
    try:
        async with database.sessions() as session:
            visibility = await visibility_for(session, Identity(id=VIEWER))
            request = ComparisonRequest(left_id="L", right_id="R")
            found = await object_comparison.compare_objects(session, visibility, request)
    finally:
        await database.close()

    # Then the response is the pinned snapshot, byte for byte, which lineage never changes.
    assert response.status_code == 200, response.text
    assert sha256(response.content).hexdigest() == COMPARE_ROUTE_SHA256
    assert "lineage" not in response.text
    # And each neighbour carries the evidence of its links to L and R only in process.
    assert [(n.id, n.lineage) for n in found.linked_to_both] == [
        ("N2", ("EV-A1",)),
        ("N1", ("EV-A1",)),
    ]
    assert found.model_dump(mode="json") == response.json()


async def test_a_cut_path_page_still_holds_the_lineage_of_the_whole_path_it_names(
    settings: Settings,
) -> None:
    # Given the six-link chain S0-S6, whose long evidence cuts the first page short.
    await seed_paths(settings)
    database = Database(settings)
    try:
        # When the path's first page is read.
        result = await path_tool(
            database, settings, object_id="S0", other_object_id="S6", max_hops=6
        )
    finally:
        await database.close()

    # Then the page leaves later steps out, yet its summary names every object on the path, so
    # its lineage holds every path object's source and all evidence of every path link.
    data = result.data
    assert isinstance(data, dict) and data["next_offset"] is not None
    assert [step["step"] for step in data["items"][1:]] != [1, 2, 3, 4, 5, 6]
    path = [f"EV-S{i}" for i in range(7)]
    links = [f"EV-S{step}-{index}" for step in range(1, 7) for index in (1, 2, 3)]
    assert set(path + links) <= set(result.lineage)


@pytest.mark.parametrize("tool", ["analyze_path", "compare_objects"])
async def test_a_later_page_holds_the_sources_of_the_objects_it_names(
    settings: Settings, tool: str
) -> None:
    # Given each tool's seed, read from an offset past its first item, where neither the path
    # summary nor the comparison header is on the page.
    config = scripted(settings)
    if tool == "analyze_path":
        await seed_paths(config)
    else:
        await seeded(config, tool)
    database = Database(config)
    try:
        # When a later page is read.
        if tool == "analyze_path":
            result = await path_tool(
                database, config, object_id="S0", other_object_id="S6", max_hops=6, offset=3
            )
        else:
            result = await compare_tool(
                database, config, object_id="L", other_object_id="R", offset=1
            )
    finally:
        await database.close()

    # Then its lineage still holds both called objects' sources, and on a path page each step's
    # starting object's source, so hiding any of them later hides the turn that read the page.
    data = result.data
    assert isinstance(data, dict) and data["items"], data
    if tool == "analyze_path":
        starts = {f"EV-{item['from_id']}" for item in data["items"] if "from_id" in item}
        assert starts and {"EV-S0", "EV-S6", *starts} <= set(result.lineage)
    else:
        assert {"EV-L", "EV-R"} <= set(result.lineage)


@pytest.mark.parametrize("tool", ["analyze_path", "compare_objects"])
async def test_every_item_carries_the_called_objects_sources(settings: Settings, tool: str) -> None:
    # Given a path from A to C with common neighbours, and a comparison of L and R with rows,
    # objects linked to both and direct links: every kind of item each tool returns.
    if tool == "analyze_path":
        await seed_paths(settings)
    else:
        await seed_comparison(settings)
    database = Database(settings)
    try:
        # When each tool's items are built, before any page is cut from them.
        if tool == "analyze_path":
            found = await path_items(database, settings, object_id="A", other_object_id="C")
        else:
            found = await compare_items(database, settings, object_id="L", other_object_id="R")
    finally:
        await database.close()

    # Then every item, read alone as a later page might hold it, carries both called objects'
    # sources, and each path step also its starting object's source.
    called = {"EV-A", "EV-C"} if tool == "analyze_path" else {"EV-L", "EV-R"}
    data = [item.data for item in found]
    assert all(isinstance(d, dict) for d in data)
    kinds = {frozenset(d) for d in data if isinstance(d, dict)}
    assert len(kinds) == (3 if tool == "analyze_path" else 4), kinds
    for item in found:
        assert called <= set(item.lineage), item.data
        if isinstance(item.data, dict) and "from_id" in item.data:
            assert f"EV-{item.data['from_id']}" in item.lineage, item.data
