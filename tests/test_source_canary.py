"""The canary crawl: vic (T0004) requests every filtered route and finds nothing of seed-canary.

seed-canary is granted to T0001, T0005 and T0006 only. Each crawl plants the token CANARY-7f3a in
its schema, then requests exactly the routes of its static list. A response leaks when it
contains "canary" in any case, a planted id, or differs from the same request for a random id.
"""

import json
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from route_inventory import ROUTES, C
from source_canary_seed import (
    CANARY,
    CANARY_EVIDENCE,
    CANARY_HYPOTHESIS,
    CANARY_LINK,
    CANARY_MERGED,
    CANARY_NAME,
    CANARY_NOTE,
    CANARY_OBJECT,
    CANARY_SOURCE,
    CANARY_TASK,
    CANARY_TEXT,
    CANARY_VALUE,
    LINKED_WATCH_ID,
    ROOT_HYPOTHESIS,
    WATCH_ID,
    Lab,
    Planted,
    access,
    plant_harbor,
    plant_imports,
    plant_lab,
    retrieved,
    write,
)
from sqlalchemy import text
from test_dataset_support import decision as revision_decision
from test_import_api import jade  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_organisation_ai import clients_for
from test_summary_api_support import review_summary

from harbor.analytical_contracts import AnalyticalToolCall
from harbor.analytical_tools import HANDLERS, execute_tool
from harbor.assistant.tool_plugins.analyze_path.tool import analyze_path
from harbor.assistant.tool_plugins.case_timeline.tool import case_timeline
from harbor.assistant.tool_plugins.compare_objects.tool import compare_objects
from harbor.assistant.tool_plugins.query_objects.tool import query_objects
from harbor.assistant.tool_plugins.suggest_graph_view.tool import suggest_graph_view
from harbor.auth import Identity
from harbor.config import Settings
from harbor.dataset_records import IngestionSession
from harbor.ontology_rows import LinkRow
from harbor.ontology_writes import Cause, delete_records
from harbor.source_policy import visibility_for
from harbor.store import load_workspace
from harbor.viewer_workspace import assistant_scope
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
Clients = Callable[[str], httpx.AsyncClient]
ROOT: Final = Path(__file__).parents[1]
SCRIPTED: Final = ROOT / "tests/qa_profiles/scripted.yml"
LEAK: Final = re.compile("canary", re.IGNORECASE)
# The web's withheld words (contract D-15) and "unavailable" (D-56): no crawled answer hints that
# something is withheld.
WITHHELD: Final = re.compile(
    "withh|hidden|hide|restrict|access|mark|permission|redact|clearance|unavail", re.IGNORECASE
)
NOTICE: Final = "This turn is no longer available."
HIGHER: Final = "Only a higher Team or a global approver can approve this change"
GRAPH_TOOLS: Final = {
    "analyze_path": analyze_path,
    "compare_objects": compare_objects,
    "suggest_graph_view": suggest_graph_view,
}
GRAPH_QUESTIONS: Final = {
    "analyze_path": "QA:path {visible} {named}",
    "compare_objects": "QA:compare {named} {visible}",
    "suggest_graph_view": "QA:view {visible} {named}",
}
HARBOR_ROUTES: Final = (
    ("GET", f"{C}/workspace"),
    ("GET", f"{C}/search"),
    ("GET", f"{C}/brief"),
    ("GET", f"{C}/ontology"),
    ("GET", f"{C}/objects"),
    ("GET", f"{C}/changes"),
    ("GET", f"{C}/triggers"),
    ("GET", f"{C}/triggers/{{trigger_id}}/versions"),
    ("GET", f"{C}/triggers/{{trigger_id}}/firings"),
    ("GET", f"{C}/graph/views"),
    ("GET", f"{C}/conversations/search"),
    ("GET", f"{C}/action-types/{{action_id}}/log"),
    ("GET", f"{C}/datasets"),
    ("GET", f"{C}/summaries"),
    ("GET", f"{C}/join-references"),
    ("GET", f"{C}/imports"),
    ("GET", f"{C}/review/queue"),
    ("GET", f"{C}/jobs"),
    ("GET", f"{C}/dashboards"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions/{{version}}"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions/{{version}}/panels/{{panel_id}}"),
    ("GET", f"{C}/objects/{{object_id}}"),
    ("GET", f"{C}/objects/{{object_id}}/history"),
    ("GET", f"{C}/conversations/{{conversation_id}}"),
    ("GET", f"{C}/graph/views/{{view_id}}"),
    ("DELETE", f"{C}/graph/views/{{view_id}}"),
    ("GET", f"{C}/object-sets/saved"),
    ("GET", f"{C}/object-sets/saved/{{set_id}}"),
    ("DELETE", f"{C}/object-sets/saved/{{set_id}}"),
    ("GET", f"{C}/evidence/{{evidence_id}}/download"),
    ("GET", f"{C}/objects/{{object_id}}/assertions/{{assertion_id}}/lineage"),
    ("GET", f"{C}/conversations/{{conversation_id}}/turns/{{turn_id}}/trace"),
    ("POST", f"{C}/object-sets/query"),
    ("POST", f"{C}/object-sets/saved/{{set_id}}/query"),
    ("POST", f"{C}/graph"),
    ("POST", f"{C}/types/preview"),
    ("POST", f"{C}/graph/analyze"),
    ("POST", f"{C}/proposals"),
    ("POST", f"{C}/proposals/{{proposal_id}}/review"),
    ("POST", f"{C}/conversations/{{conversation_id}}/turns"),
    ("POST", f"{C}/conversations/{{conversation_id}}/turns/{{turn_id}}/cancel"),
    ("POST", f"{C}/runs"),
    ("POST", f"{C}/objects/validate"),
    ("POST", f"{C}/links/validate"),
    ("POST", f"{C}/objects/compare"),
    ("POST", f"{C}/entities/query"),
    ("GET", f"{C}/entities/search"),
    ("POST", f"{C}/objects/compare-many"),
    ("GET", f"{C}/objects/{{object_id}}/timeline"),
    ("GET", f"{C}/dashboard/kpis"),
    ("GET", f"{C}/sources"),
    ("GET", f"{C}/sources/{{evidence_id}}"),
    ("POST", f"{C}/assistant/suggestions"),
)
LAB_ROUTES: Final = (
    ("GET", f"{C}/workspace"),
    ("GET", f"{C}/ontology"),
    ("GET", f"{C}/datasets"),
    ("GET", f"{C}/operations"),
    ("GET", f"{C}/summaries"),
    ("GET", f"{C}/join-references"),
    ("GET", f"{C}/summaries/{{summary_id}}"),
    ("GET", f"{C}/summaries/{{summary_id}}/runs"),
    ("GET", f"{C}/datasets/{{dataset_id}}/uploads"),
    ("GET", f"{C}/datasets/{{dataset_id}}/revisions"),
    ("GET", f"{C}/datasets/{{dataset_id}}/revisions/{{revision_id}}"),
    ("GET", f"{C}/datasets/{{dataset_id}}/history"),
    ("GET", f"{C}/join-references/{{dataset_id}}/{{revision_id}}"),
    ("GET", f"{C}/datasets/{{dataset_id}}/uploads/{{upload_id}}/source"),
    ("GET", f"{C}/objects/{{object_id}}/assertions/{{assertion_id}}/lineage"),
    ("GET", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}"),
    ("GET", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}/groups/{{group_index}}/contributions"),
    ("POST", f"{C}/datasets/{{dataset_id}}/revisions/{{revision_id}}/approve"),
    ("POST", f"{C}/datasets/{{dataset_id}}/revisions/{{revision_id}}/reject"),
    ("POST", f"{C}/datasets/{{dataset_id}}/revisions/{{revision_id}}/cancel"),
    ("POST", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}/approve"),
    ("POST", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}/reject"),
    ("POST", f"{C}/summaries/{{summary_id}}/runs/{{run_id}}/cancel"),
    ("POST", f"{C}/summaries/{{summary_id}}/runs"),
    ("POST", f"{C}/runs/{{run_id}}/cancel"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions/{{version}}"),
    ("GET", f"{C}/dashboards/{{dashboard_id}}/versions/{{version}}/panels/{{panel_id}}"),
)
IMPORT_ROUTES: Final = (
    ("GET", f"{C}/imports"),
    ("POST", f"{C}/imports/preview"),
    ("GET", f"{C}/imports/{{batch_id}}/source"),
    ("GET", f"{C}/imports/{{batch_id}}/canonical"),
    ("POST", f"{C}/imports/{{batch_id}}/approve"),
    ("POST", f"{C}/imports/{{batch_id}}/rollback"),
)


@dataclass
class Probe:
    method: str
    route: str
    path: str
    body: Any = None
    random: str | None = None
    random_body: Any = None


@dataclass
class Decision:
    """A decision route on a canary item, the same route for a random id, and what vic hears."""

    hidden: str
    random: str
    body: dict[str, Any]
    for_vic: tuple[int, str]
    detail: str


@dataclass
class Crawl:
    tokens: tuple[str, ...]
    visible: str = ""
    hidden: str = ""
    probes: list[Probe] = field(default_factory=list)
    called: set[tuple[str, str]] = field(default_factory=set)
    decisions: list[Decision] = field(default_factory=list)

    def add(self, method: str, route: str, path: str, body: Any = None, **kw: Any) -> None:
        self.probes.append(Probe(method, C + route, path, body, **kw))


def leaked(body: str, tokens: tuple[str, ...]) -> list[str]:
    hits = [t for t in tokens if t.lower() in body.lower()]
    return [*hits, *LEAK.findall(body)[:1]]


def withheld(body: str) -> list[str]:
    """The withheld words in an answer's values (JSON keys are contract field names)."""
    try:
        parsed = json.loads(body)
    except ValueError:
        return WITHHELD.findall(body)
    found: list[str] = []
    pending: list[Any] = [parsed]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            found += WITHHELD.findall(value)
        elif isinstance(value, dict):
            pending += value.values()
        elif isinstance(value, list):
            pending += value
    return found


def without_date(response: httpx.Response) -> dict[str, str]:
    return {k: v for k, v in response.headers.items() if k != "date"}


async def leaks(client: httpx.AsyncClient, crawl: Crawl) -> list[str]:
    found: list[str] = []
    for probe in crawl.probes:
        assert ROUTES[(probe.method, probe.route)][0] == "filtered", probe.route
        response = await client.request(probe.method, probe.path, json=probe.body)
        crawl.called.add((probe.method, probe.route))
        print(f"{probe.method:6} {response.status_code} {probe.path}")
        hits = leaked(response.text, crawl.tokens)
        if hits:
            found.append(f"{probe.method} {probe.route}: contains {hits}")
        words = withheld(response.text)
        if words:
            found.append(f"{probe.method} {probe.route}: says {sorted(set(words))}")
        if probe.random is not None:
            other = await client.request(
                probe.method,
                probe.random,
                json=probe.random_body if probe.random_body is not None else probe.body,
            )
            if (response.status_code, response.content, without_date(response)) != (
                other.status_code,
                other.content,
                without_date(other),
            ):
                found.append(f"{probe.method} {probe.route}: differs from a random identifier")
    return found


@pytest.fixture
async def harbor(
    client: httpx.AsyncClient, settings: Settings, client_as: Clients
) -> AsyncIterator[Crawl]:
    planted = await plant_harbor(client, settings, client_as)
    yield await harbor_crawl(client, settings, planted)


async def harbor_crawl(client: httpx.AsyncClient, settings: Settings, planted: Planted) -> Crawl:
    assert CANARY_EVIDENCE in await retrieved(settings, planted.turn_id), "the probed turn"
    h, o = planted.host_id, CANARY_OBJECT
    conversation, turn = planted.conversation, planted.turn_id
    version = (await client.get(f"{C}/workspace")).json()["meta"]["version"]
    crawl = Crawl(
        tokens=(
            CANARY,
            CANARY_TEXT,
            CANARY_SOURCE,
            planted.proposal_id,
            planted.gils_dashboard,
            *planted.firing_ids,
        ),
        visible=h,
        hidden=o,
    )
    for route, path in (
        ("/workspace", "/workspace"),
        ("/search", "/search?q=harbour+meeting"),
        ("/brief", "/brief"),
        ("/ontology", "/ontology"),
        ("/objects", "/objects?limit=100&q=courier"),
        ("/changes", "/changes?before=head&limit=100"),
        ("/triggers", "/triggers"),
        ("/triggers/{trigger_id}/versions", f"/triggers/{WATCH_ID}/versions"),
        ("/triggers/{trigger_id}/versions", f"/triggers/{LINKED_WATCH_ID}/versions"),
        ("/triggers/{trigger_id}/firings", f"/triggers/{WATCH_ID}/firings"),
        ("/graph/views", "/graph/views"),
        ("/conversations/search", "/conversations/search?q=harbour"),
        ("/action-types/{action_id}/log", "/action-types/create_task/log"),
        ("/datasets", "/datasets"),
        ("/summaries", "/summaries"),
        ("/join-references", "/join-references"),
        ("/imports", "/imports"),
        ("/review/queue", "/review/queue?tab=all"),
        ("/review/queue", "/review/queue?tab=mine"),
        ("/review/queue", "/review/queue?tab=awaiting"),
        ("/jobs", "/jobs"),
        ("/dashboards", "/dashboards"),
        ("/dashboards/{dashboard_id}", f"/dashboards/{planted.caras_dashboard}"),
        ("/dashboards/{dashboard_id}/versions", f"/dashboards/{planted.caras_dashboard}/versions"),
        (
            "/dashboards/{dashboard_id}/versions/{version}",
            f"/dashboards/{planted.caras_dashboard}/versions/1",
        ),
        (
            "/dashboards/{dashboard_id}/versions/{version}/panels/{panel_id}",
            f"/dashboards/{planted.caras_dashboard}/versions/1/panels/{planted.graph_panel}",
        ),
        ("/objects/{object_id}", f"/objects/{h}"),
        ("/objects/{object_id}/history", f"/objects/{h}/history"),
        ("/objects/{object_id}", f"/objects/{planted.merged_into}"),
        ("/conversations/{conversation_id}", conversation.removeprefix(C)),
        ("/graph/views/{view_id}", f"/graph/views/{planted.view_id}"),
        ("/object-sets/saved", "/object-sets/saved"),
        ("/object-sets/saved/{set_id}", f"/object-sets/saved/{planted.saved_set_id}"),
    ):
        crawl.add("GET", route, C + path)
    gils = planted.gils_dashboard
    unknown = str(uuid4())
    for route, hidden, random in (
        ("/dashboards/{dashboard_id}", f"/dashboards/{gils}", f"/dashboards/{unknown}"),
        (
            "/dashboards/{dashboard_id}/versions",
            f"/dashboards/{gils}/versions",
            f"/dashboards/{unknown}/versions",
        ),
        (
            "/dashboards/{dashboard_id}/versions/{version}",
            f"/dashboards/{gils}/versions/1",
            f"/dashboards/{unknown}/versions/1",
        ),
        (
            "/evidence/{evidence_id}/download",
            f"/evidence/{CANARY_EVIDENCE}/download",
            "/evidence/E-X/download",
        ),
        ("/objects/{object_id}", f"/objects/{o}", "/objects/OBJ-X"),
        ("/objects/{object_id}/history", f"/objects/{o}/history", "/objects/OBJ-X/history"),
        (
            "/objects/{object_id}/assertions/{assertion_id}/lineage",
            f"/objects/{h}/assertions/{CANARY_VALUE}/lineage",
            f"/objects/{h}/assertions/A-X/lineage",
        ),
        (
            "/conversations/{conversation_id}/turns/{turn_id}/trace",
            f"{conversation.removeprefix(C)}/turns/{turn}/trace",
            f"{conversation.removeprefix(C)}/turns/{uuid4()}/trace",
        ),
    ):
        crawl.add("GET", route, C + hidden, random=C + random)
    crawl.add(
        "POST",
        "/object-sets/query",
        f"{C}/object-sets/query",
        {"set": {"kind": "base", "q": "courier"}},
    )
    crawl.add(
        "POST",
        "/object-sets/saved/{set_id}/query",
        f"{C}/object-sets/saved/{uuid4()}/query",
        {"limit": 5},
    )
    crawl.add("POST", "/graph", f"{C}/graph", {"node_ids": [h], "expand_id": h})
    host_type = (await client.get(f"{C}/objects/{h}")).json()["definition"]
    crawl.add(
        "POST",
        "/types/preview",
        f"{C}/types/preview",
        {
            "subject": "object_type",
            "type_kind": "object",
            "type_id": host_type["id"],
            "base_version": host_type["version"],
            "definition": {**host_type, "version": host_type["version"] + 1, "label": "Renamed"},
            "reason": "Probe the preview",
        },
    )
    crawl.add(
        "POST",
        "/graph",
        f"{C}/graph",
        {"node_ids": [o]},
        random=f"{C}/graph",
        random_body={"node_ids": ["OBJ-X"]},
    )
    crawl.add(
        "POST",
        "/graph/analyze",
        f"{C}/graph/analyze",
        {"source_id": o, "target_id": h},
        random=f"{C}/graph/analyze",
        random_body={"source_id": "OBJ-X", "target_id": h},
    )
    task = {
        "title": "Probe",
        "action": "create_task",
        "expected_version": version,
        "idempotency_key": str(uuid4()),
    }
    crawl.add(
        "POST",
        "/proposals",
        f"{C}/proposals",
        task | {"evidence_ids": [CANARY_EVIDENCE]},
        random=f"{C}/proposals",
        random_body=task | {"evidence_ids": ["E-X"], "idempotency_key": str(uuid4())},
    )
    review = f"{C}/proposals/{planted.proposal_id}/review"
    crawl.add(
        "POST",
        "/proposals/{proposal_id}/review",
        review,
        {"decision": "approved"},
        random=f"{C}/proposals/{uuid4()}/review",
    )
    crawl.decisions.append(
        Decision(
            review,
            f"{C}/proposals/{uuid4()}/review",
            {"decision": "approved"},
            (403, HIGHER),
            "Proposal not found",
        )
    )
    turns = f"{conversation}/turns"
    asked = {"question": "Who met at the harbour?", "mode": "evidence_search"}
    crawl.add(
        "POST",
        "/conversations/{conversation_id}/turns",
        turns,
        asked | {"selected_ids": [o], "request_id": str(uuid4())},
        random=turns,
        random_body=asked | {"selected_ids": ["OBJ-X"], "request_id": str(uuid4())},
    )
    crawl.add(
        "POST",
        "/conversations/{conversation_id}/turns/{turn_id}/cancel",
        f"{turns}/{turn}/cancel",
        random=f"{turns}/{uuid4()}/cancel",
    )
    crawl.add(
        "POST", "/runs", f"{C}/runs", {"question": "harbour meeting", "mode": "evidence_search"}
    )
    record = (await client.get(f"{C}/objects/{o}")).json()["object"]
    candidate = record | {"id": "CANDIDATE", "name": "Probe person"}
    crawl.add(
        "POST",
        "/objects/validate",
        f"{C}/objects/validate",
        candidate,
        random=f"{C}/objects/validate",
        random_body=candidate | {"source": record["source"] | {"evidence_id": "E-X"}},
    )
    links = (await client.get(f"{C}/objects/{h}")).json()["links"]
    plain = next(item for item in links if item["id"] != CANARY_LINK)
    moved = plain | {"id": "CANDIDATE-LINK", "source_id": o}
    crawl.add(
        "POST",
        "/links/validate",
        f"{C}/links/validate",
        moved,
        random=f"{C}/links/validate",
        random_body=moved | {"source_id": "OBJ-X"},
    )
    compare = f"{C}/objects/compare"
    crawl.add(
        "POST",
        "/objects/compare",
        compare,
        {"left_id": h, "right_id": o},
        random=compare,
        random_body={"left_id": h, "right_id": "OBJ-X"},
    )
    canary_link = await write(settings, lambda session: session.get(LinkRow, CANARY_LINK))
    neighbour = plain["target_id"] if plain["source_id"] == h else plain["source_id"]
    for left_id, right_id in ((h, neighbour), (canary_link.target_id, neighbour)):
        crawl.add("POST", "/objects/compare", compare, {"left_id": left_id, "right_id": right_id})
    entity_probes(crawl, h, o, host_type["id"], neighbour)
    copilot_probes(crawl, h, o)
    # Last, so every probe above still reads vic's view and saved set of the canary object
    crawl.add(
        "DELETE",
        "/graph/views/{view_id}",
        f"{C}/graph/views/{planted.view_id}?expected_version=1",
    )
    crawl.add(
        "DELETE",
        "/object-sets/saved/{set_id}",
        f"{C}/object-sets/saved/{planted.saved_set_id}?expected_version=1",
    )
    return crawl


def entity_probes(crawl: Crawl, h: str, o: str, host_type_id: str, neighbour: str) -> None:
    query = f"{C}/entities/query"
    crawl.add("POST", "/entities/query", query, {"type_id": host_type_id, "per_page": 50})
    crawl.add(
        "POST",
        "/entities/query",
        query,
        {"type_id": host_type_id, "q": "CANARY", "per_page": 50},
        random=query,
        random_body={"type_id": host_type_id, "q": "zzqx", "per_page": 50},
    )
    crawl.add(
        "POST",
        "/entities/query",
        query,
        {"type_id": host_type_id, "sort": "name", "order": "desc", "per_page": 50},
    )
    crawl.add("GET", "/entities/search", f"{C}/entities/search?q=courier")
    crawl.add(
        "GET",
        "/entities/search",
        f"{C}/entities/search?q={CANARY}",
        random=f"{C}/entities/search?q=zzqx-7f3a",
    )
    many = f"{C}/objects/compare-many"
    crawl.add(
        "POST",
        "/objects/compare-many",
        many,
        {"object_ids": [h, o]},
        random=many,
        random_body={"object_ids": [h, "OBJ-X"]},
    )
    crawl.add("POST", "/objects/compare-many", many, {"object_ids": [h, neighbour]})
    crawl.add(
        "GET",
        "/objects/{object_id}/timeline",
        f"{C}/objects/{o}/timeline",
        random=f"{C}/objects/OBJ-X/timeline",
    )
    crawl.add("GET", "/objects/{object_id}/timeline", f"{C}/objects/{h}/timeline")
    crawl.add("GET", "/dashboard/kpis", f"{C}/dashboard/kpis")
    crawl.add("GET", "/sources", f"{C}/sources?q=harbour&per_page=50")
    crawl.add("GET", "/sources", f"{C}/sources?per_page=50")
    crawl.add(
        "GET",
        "/sources/{evidence_id}",
        f"{C}/sources/{CANARY_EVIDENCE}",
        random=f"{C}/sources/E-X",
    )


def copilot_probes(crawl: Crawl, h: str, o: str) -> None:
    suggestions = f"{C}/assistant/suggestions"

    def detail(focus: str) -> dict[str, Any]:
        view = {"view": "entities.detail", "title": "Entity", "route": f"/entities/{focus}"}
        return {"view": view | {"focus_id": focus, "object_ids": [h, focus]}}

    def graph(other: str, link: str) -> dict[str, Any]:
        view = {"view": "graph", "title": "Graph", "route": "/graph", "selection_ids": [h, other]}
        return {"view": view | {"graph": {"node_ids": [h, other], "link_ids": [link]}}}

    crawl.add(
        "POST",
        "/assistant/suggestions",
        suggestions,
        detail(o),
        random=suggestions,
        random_body=detail("OBJ-X"),
    )
    crawl.add(
        "POST",
        "/assistant/suggestions",
        suggestions,
        graph(o, CANARY_LINK),
        random=suggestions,
        random_body=graph("OBJ-X", "LINK-X"),
    )


@pytest.fixture
async def lab(
    client: httpx.AsyncClient,
    settings: Settings,
    client_as: Clients,
    dataset_lab: None,
) -> Crawl:
    planted = await plant_lab(client, settings, client_as)
    return lab_crawl(planted)


def lab_crawl(planted: Lab) -> Crawl:
    reference = planted.revision
    d = f"{C}/datasets/{reference.dataset_id}"
    summary = planted.summary.summary.id
    runs = f"{C}/summaries/{summary}/runs"
    crawl = Crawl(
        tokens=(
            CANARY,
            reference.upload_id,
            planted.hidden_upload,
            planted.run_id,
            reference.id,
            planted.pending.id,
        ),
        visible=planted.joined_object,
        hidden=stable_id_of(reference),
    )
    for route, path in (
        ("/workspace", "/workspace"),
        ("/ontology", "/ontology"),
        ("/datasets", "/datasets"),
        ("/operations", "/operations"),
        ("/summaries", "/summaries"),
        ("/join-references", "/join-references"),
        ("/summaries/{summary_id}", f"/summaries/{summary}"),
        ("/summaries/{summary_id}/runs", f"/summaries/{summary}/runs"),
    ):
        crawl.add("GET", route, C + path)
    for route, path in (
        ("/datasets/{dataset_id}/uploads", "/uploads"),
        ("/datasets/{dataset_id}/revisions", "/revisions"),
        ("/datasets/{dataset_id}/history", "/history"),
    ):
        crawl.add("GET", route, d + path)
    joined = planted.joined
    crawl.add(
        "GET",
        "/datasets/{dataset_id}/revisions/{revision_id}",
        f"{C}/datasets/{joined.dataset_id}/revisions/{joined.id}",
        random=f"{C}/datasets/{joined.dataset_id}/revisions/{uuid4()}",
    )
    crawl.add(
        "GET",
        "/join-references/{dataset_id}/{revision_id}",
        f"{C}/join-references/{reference.dataset_id}/{reference.id}",
        random=f"{C}/join-references/{reference.dataset_id}/{uuid4()}",
    )
    crawl.add(
        "GET",
        "/datasets/{dataset_id}/uploads/{upload_id}/source",
        f"{d}/uploads/{reference.upload_id}/source",
        random=f"{d}/uploads/{uuid4()}/source",
    )
    crawl.add(
        "GET",
        "/datasets/{dataset_id}/revisions/{revision_id}",
        f"{d}/revisions/{planted.pending.id}",
        random=f"{d}/revisions/{uuid4()}",
    )
    crawl.add(
        "GET",
        "/objects/{object_id}/assertions/{assertion_id}/lineage",
        f"{C}/objects/{planted.joined_object}/assertions/{planted.joined_assertion}/lineage",
        random=f"{C}/objects/{planted.joined_object}/assertions/A-X/lineage",
    )
    for route, suffix in (
        ("/summaries/{summary_id}/runs/{run_id}", ""),
        (
            "/summaries/{summary_id}/runs/{run_id}/groups/{group_index}/contributions",
            "/groups/0/contributions",
        ),
    ):
        crawl.add(
            "GET", route, f"{runs}/{planted.run_id}{suffix}", random=f"{runs}/{uuid4()}{suffix}"
        )
    for verb in ("approve", "reject", "cancel"):
        revision = revision_decision(planted.pending).model_dump(mode="json")
        run = review_summary(planted.run).model_dump(mode="json")
        crawl.add(
            "POST",
            f"/datasets/{{dataset_id}}/revisions/{{revision_id}}/{verb}",
            f"{d}/revisions/{planted.pending.id}/{verb}",
            revision,
            random=f"{d}/revisions/{uuid4()}/{verb}",
        )
        crawl.add(
            "POST",
            f"/summaries/{{summary_id}}/runs/{{run_id}}/{verb}",
            f"{runs}/{planted.run_id}/{verb}",
            run,
            random=f"{runs}/{uuid4()}/{verb}",
        )
        if verb != "cancel":
            crawl.decisions.append(
                Decision(
                    f"{d}/revisions/{planted.pending.id}/{verb}",
                    f"{d}/revisions/{uuid4()}/{verb}",
                    revision,
                    (404, "Revision not found"),
                    "Revision not found",
                )
            )
            crawl.decisions.append(
                Decision(
                    f"{runs}/{planted.run_id}/{verb}",
                    f"{runs}/{uuid4()}/{verb}",
                    run,
                    (404, "Summary run not found"),
                    "Summary run not found",
                )
            )
    # A preview job's id is its revision's id (D-8)
    preview_job = f"{C}/runs/{planted.pending.id}/cancel"
    crawl.add("POST", "/runs/{run_id}/cancel", preview_job, random=f"{C}/runs/{uuid4()}/cancel")
    crawl.decisions.append(
        Decision(
            preview_job, f"{C}/runs/{uuid4()}/cancel", {}, (404, "Run not found"), "Run not found"
        )
    )
    crawl.add(
        "POST",
        "/summaries/{summary_id}/runs",
        runs,
        {
            "definition_version": planted.summary.definition.version,
            "input_revision_id": planted.pending.id,
            "expected_version": 1,
            "request_id": str(uuid4()),
        },
        random=runs,
        random_body={
            "definition_version": planted.summary.definition.version,
            "input_revision_id": str(uuid4()),
            "expected_version": 1,
            "request_id": str(uuid4()),
        },
    )
    board = f"{C}/dashboards/{planted.dashboard_id}"
    for route, suffix in (
        ("/dashboards/{dashboard_id}", ""),
        ("/dashboards/{dashboard_id}/versions", "/versions"),
        ("/dashboards/{dashboard_id}/versions/{version}", "/versions/1"),
    ):
        crawl.add("GET", route, board + suffix)
    crawl.add(
        "GET",
        "/dashboards/{dashboard_id}/versions/{version}/panels/{panel_id}",
        f"{board}/versions/1/panels/{planted.panel_id}",
        random=f"{board}/versions/1/panels/{uuid4()}",
    )
    return crawl


def stable_id_of(revision: Any) -> str:
    from harbor.ids import stable_id

    return stable_id(revision.dataset_id, "001")


@pytest.fixture
async def imports(
    client: httpx.AsyncClient,
    settings: Settings,
    org: org_fixture.Org,
    jade: None,  # noqa: F811
) -> Crawl:
    staged = await plant_imports(client)
    batch = staged["id"]
    body = {
        "expected_version": staged["expected_version"],
        "source_sha256": staged["source_sha256"],
        "acknowledged": True,
    }
    api = f"{C}/imports"
    crawl = Crawl(tokens=(batch,))
    crawl.add("GET", "/imports", api)
    crawl.add("POST", "/imports/preview", f"{api}/preview")
    for suffix in ("source", "canonical"):
        crawl.add(
            "GET",
            f"/imports/{{batch_id}}/{suffix}",
            f"{api}/{batch}/{suffix}",
            random=f"{api}/{uuid4()}/{suffix}",
        )
    for verb in ("approve", "rollback"):
        crawl.add(
            "POST",
            f"/imports/{{batch_id}}/{verb}",
            f"{api}/{batch}/{verb}",
            body,
            random=f"{api}/{uuid4()}/{verb}",
        )
        crawl.decisions.append(
            Decision(
                f"{api}/{batch}/{verb}",
                f"{api}/{uuid4()}/{verb}",
                body,
                (403, HIGHER),
                "Import batch not found",
            )
        )
    return crawl


@pytest.fixture
def crawl(request: pytest.FixtureRequest) -> Crawl:
    # The parameter names one crawl's fixture, so the test seeds the workspace only once.
    return request.getfixturevalue(request.param)


async def test_the_harbor_crawl_as_vic_is_clean(harbor: Crawl, client_as: Clients) -> None:
    # Given the harbor scenario with seed-canary planted in every family
    # When vic requests every route of the harbor crawl
    found = await leaks(client_as("vic"), harbor)

    # Then no response names the canary, and the crawl called exactly its listed routes
    assert found == [], "\n".join(["leaking routes:", *found])
    assert harbor.called == set(HARBOR_ROUTES), "the crawl's routes differ from its list"

    # And the root-source hypothesis citing the canary evidence keeps only its visible citation
    workspace = (await client_as("vic").get(f"{C}/workspace")).json()
    hypotheses = {h["id"]: h for h in workspace["hypotheses"]}
    assert len(hypotheses[ROOT_HYPOTHESIS]["supporting"]) == 1


async def test_the_lab_crawl_as_vic_is_clean(lab: Crawl, client_as: Clients) -> None:
    # Given gil's upload in seed-canary, its run and panel, and a join over it
    # When vic requests every route of the lab crawl
    found = await leaks(client_as("vic"), lab)

    # Then no response names the canary, and the crawl called exactly its listed routes
    assert found == [], "\n".join(["leaking routes:", *found])
    assert lab.called == set(LAB_ROUTES), "the crawl's routes differ from its list"

    # And cara, a reader of seed-canary, reads the run vic can't
    runs = [p for p in lab.probes if p.route == C + "/summaries/{summary_id}/runs/{run_id}"]
    assert (await client_as("cara").get(runs[0].path)).status_code == 200

    # And cara reads the dashboard panel over that run, which vic's dashboard leaves out
    board = next(p for p in lab.probes if p.route == C + "/dashboards/{dashboard_id}")
    panels = (await client_as("cara").get(board.path)).json()["panels"]
    assert [panel["run_id"] for panel in panels] == [runs[0].path.rsplit("/", 1)[1]]
    assert (await client_as("vic").get(board.path)).json()["panels"] == []


async def test_the_import_crawl_as_vic_is_clean(imports: Crawl, client_as: Clients) -> None:
    # Given a seed batch staged into the empty workspace, whose rows carry every seed source
    # When vic, who doesn't read every seed source, requests every route of the import crawl
    found = await leaks(client_as("vic"), imports)

    # Then no response names the batch, and the crawl called exactly its listed routes
    assert found == [], "\n".join(["leaking routes:", *found])
    assert imports.called == set(IMPORT_ROUTES), "the crawl's routes differ from its list"


def test_every_filtered_route_is_crawled() -> None:
    # Given the routes the inventory marks filtered, and the routes the three crawls request
    filtered = {key for key, (kind, _) in ROUTES.items() if kind == "filtered"}
    crawled = {*HARBOR_ROUTES, *LAB_ROUTES, *IMPORT_ROUTES}

    # Then the crawls request every filtered route, and only filtered routes
    missing = sorted(f"{m} {p}" for m, p in filtered - crawled)
    assert missing == [], "\n".join(["filtered routes never crawled:", *missing])
    unfiltered = sorted(f"{m} {p}" for m, p in crawled - filtered)
    assert unfiltered == [], "\n".join(["crawled routes that aren't filtered:", *unfiltered])
    for route in (
        ("GET", f"{C}/review/queue"),
        ("GET", f"{C}/operations"),
        ("GET", f"{C}/jobs"),
        ("GET", f"{C}/dashboards"),
        ("GET", f"{C}/dashboards/{{dashboard_id}}"),
        ("GET", f"{C}/dashboards/{{dashboard_id}}/versions"),
        ("GET", f"{C}/dashboards/{{dashboard_id}}/versions/{{version}}"),
    ):
        assert route in crawled, route


async def test_cara_reads_every_canary_family(harbor: Crawl, client_as: Clients) -> None:
    cara = client_as("cara")

    # Given the harbor plant
    # When cara, whose Team reads seed-canary, reads each family's route
    workspace = (await cara.get(f"{C}/workspace")).text
    dashboards = (await cara.get(f"{C}/dashboards")).text
    firings = (await cara.get(f"{C}/triggers/{WATCH_ID}/firings")).text
    triggers = (await cara.get(f"{C}/triggers")).text
    search = (await cara.get(f"{C}/search", params={"q": "harbour meeting"})).text

    # Then every planted token is there
    for token in (
        CANARY_OBJECT,
        CANARY_EVIDENCE,
        CANARY_NOTE,
        CANARY_TASK,
        CANARY_HYPOTHESIS,
        CANARY_MERGED,
        "Follow the courier",
    ):
        assert token in workspace, token
    assert f"{CANARY} board" in dashboards
    assert CANARY_OBJECT in firings
    assert CANARY_OBJECT in triggers
    assert CANARY_EVIDENCE in search


@pytest.mark.parametrize("crawl", ["harbor", "lab", "imports"], indirect=True)
async def test_decision_probes_as_vic_answer_a_canary_id_like_a_random_id(
    crawl: Crawl, client_as: Clients
) -> None:
    vic = client_as("vic")
    assert crawl.decisions

    # Given every decision route on a canary item, beside the same route for a random id
    for decision in crawl.decisions:
        # When vic, of a read-only Team, decides on both
        hidden = await vic.post(decision.hidden, json=decision.body)
        random = await vic.post(decision.random, json=decision.body)

        # Then both answers are the same, byte for byte
        status, detail = decision.for_vic
        assert (hidden.status_code, hidden.json()) == (status, {"detail": detail}), hidden.text
        assert (hidden.content, without_date(hidden)) == (random.content, without_date(random))
        assert withheld(hidden.text) == []


# ben's Team reads every seed source, so the import batch is not hidden from him (Task 17 D-11)
@pytest.mark.parametrize("crawl", ["harbor", "lab"], indirect=True)
async def test_decision_probes_as_an_approver_answer_a_canary_id_like_a_random_id(
    crawl: Crawl, client_as: Clients
) -> None:
    ben = client_as("ben")

    # Given every decision route on a canary item, beside the same route for a random id
    for decision in crawl.decisions:
        # When ben, of an approve-capable Team that reads neither seed-canary nor T0001, decides
        hidden = await ben.post(decision.hidden, json=decision.body)
        random = await ben.post(decision.random, json=decision.body)

        # Then both are the same not-found
        assert (hidden.status_code, hidden.json()) == (404, {"detail": decision.detail})
        assert (hidden.content, without_date(hidden)) == (random.content, without_date(random))
        assert withheld(hidden.text) == []


async def test_an_approver_activating_a_trigger_on_the_canary_hears_what_a_random_object_gives(
    harbor: Crawl, client_as: Clients
) -> None:
    ana, ben, cara = client_as("ana"), client_as("ben"), client_as("cara")
    [stored] = (await cara.get(f"{C}/triggers/{LINKED_WATCH_ID}/versions")).json()
    [link_type] = {item["link_type"] for item in stored["watch"]["linked_to"]}

    # Given ana's version naming the canary object, and her version naming a random object id
    for watch_id, object_id in (("probe_named", CANARY_OBJECT), ("probe_random", f"OBJ-{uuid4()}")):
        linked = [{"link_type": link_type, "object_id": object_id}]
        definition = stored | {
            "id": watch_id,
            "label": "Probe watch",
            "watch": stored["watch"] | {"linked_to": linked},
        }
        definition.pop("version")
        saved = await ana.post(
            f"{C}/triggers/{watch_id}/versions",
            json={"request_id": str(uuid4()), "definition": definition},
        )
        assert saved.status_code == 201, saved.text

    # When ben, of an approve-capable Team that reads neither seed-canary nor T0001, activates each
    activation = {"version": 1, "expected_active_version": None}
    named = await ben.post(
        f"{C}/triggers/probe_named/activation", json=activation | {"request_id": str(uuid4())}
    )
    random = await ben.post(
        f"{C}/triggers/probe_random/activation", json=activation | {"request_id": str(uuid4())}
    )

    # Then both answers are the same, byte for byte, with no withheld word
    assert (named.status_code, named.content, without_date(named)) == (
        random.status_code,
        random.content,
        without_date(random),
    ), (named.text, random.text)
    assert withheld(named.text) == []
    assert leaked(named.text, harbor.tokens) == []


async def test_vics_own_canary_turn_shows_only_the_notice(
    harbor: Crawl, settings: Settings, client_as: Clients
) -> None:
    vic = client_as("vic")
    [conversation] = [p for p in harbor.probes if p.route == C + "/conversations/{conversation_id}"]
    [trace] = [
        p
        for p in harbor.probes
        if p.route == C + "/conversations/{conversation_id}/turns/{turn_id}/trace"
    ]
    [cancel] = [
        p
        for p in harbor.probes
        if p.route == C + "/conversations/{conversation_id}/turns/{turn_id}/cancel"
    ]

    # Given vic's turn, asked while T0004 read seed-canary and citing its evidence
    # When she reads her conversation
    detail = await vic.get(conversation.path)

    # Then the turn is the notice, naming nothing
    [turn] = detail.json()["turns"]
    assert (turn["hidden"], turn["notice"], set(turn)) == (
        True,
        NOTICE,
        {"id", "sequence", "hidden", "notice"},
    )
    assert leaked(detail.text, harbor.tokens) == []

    # And its trace and cancel answer like a random turn id, both at the AI gate and, from this
    # Mac, past it, where both are the same not-found
    config = personal(settings)
    async with clients_for(config, d16_tokens(config)) as clients:
        for client in (vic, clients["vic"]):
            for probe in (trace, cancel):
                method = "GET" if probe is trace else "POST"
                hidden = await client.request(method, probe.path)
                random = await client.request(method, probe.random or "")
                assert (hidden.status_code, hidden.content, without_date(hidden)) == (
                    random.status_code,
                    random.content,
                    without_date(random),
                )
                if client is clients["vic"]:
                    assert hidden.status_code == 404, hidden.text


async def vics_scope(session: Any, settings: Settings) -> IngestionSession:
    user = Identity(id="vic")
    workspace = await assistant_scope(session, await load_workspace(session, ontology=False), "vic")
    return IngestionSession(session, settings, user, workspace, await visibility_for(session, user))


def pairings(tool: str, visible: str, named: str) -> list[AnalyticalToolCall]:
    if tool == "suggest_graph_view":
        return [
            AnalyticalToolCall(tool=tool, object_ids=ids)
            for ids in ((visible, named), (named, visible))
        ]
    return [
        AnalyticalToolCall(tool=tool, object_id=visible, other_object_id=named),
        AnalyticalToolCall(tool=tool, object_id=named, other_object_id=visible),
    ]


@pytest.mark.parametrize("crawl", ["harbor", "lab"], indirect=True)
async def test_every_assistant_tool_answers_vic_without_canary_data(
    crawl: Crawl, settings: Settings
) -> None:
    handlers = {
        **HANDLERS,
        "case_timeline": case_timeline,
        "query_objects": query_objects,
        **GRAPH_TOOLS,
    }
    tokens = (*crawl.tokens, CANARY_NAME, crawl.hidden)
    visible, hidden = crawl.visible, crawl.hidden
    outputs: list[str] = []

    # Given the crawl's workspace, as vic's assistant reads it
    async def tools(session: Any) -> None:
        scope = await vics_scope(session, settings)
        summaries, _ = await HANDLERS["list_summaries"](
            scope, AnalyticalToolCall(tool="list_summaries")
        )
        # When every tool runs with queries and with the visible and the canary object's ids
        for name, handler in handlers.items():
            for call in (
                AnalyticalToolCall(tool=name, query="courier"),
                AnalyticalToolCall(tool=name, query=""),
                AnalyticalToolCall(tool=name, object_id=hidden),
                AnalyticalToolCall(tool=name, object_id=visible, other_object_id=hidden),
                AnalyticalToolCall(tool=name, object_id=hidden, other_object_id=visible),
                AnalyticalToolCall(tool=name, object_ids=(visible, hidden)),
                AnalyticalToolCall(tool=name, object_set='{"kind": "base", "q": "courier"}'),
                AnalyticalToolCall(tool=name, query="from:2000-01-01 to:2030-01-01"),
                *(
                    AnalyticalToolCall(
                        tool=name,
                        summary_id=str(item.data.get("summary_id", "")),
                        run_id=str(item.data.get("run_id", "")),
                    )
                    for item in summaries
                    if isinstance(item.data, dict)
                ),
            ):
                result = await execute_tool(scope, call, handler)
                outputs.append(f"{name}: {result.model_dump_json()}")

    await write(settings, tools)

    # Then no output names canary data, and the tools did answer
    found = [line[:160] for line in outputs if leaked(line, tuple(t for t in tokens if t))]
    assert found == [], "\n".join(["tool outputs naming canary data:", *found])
    assert re.search(r"\w", "".join(outputs))


def personal(settings: Settings, overlay: Path = SCRIPTED, **extra: Any) -> Settings:
    return org_fixture.development_settings(settings).model_copy(
        update={
            "personal_ai_enabled": True,
            "ai_admin_ids": "local-developer",
            "assistant_profile_patch": overlay,
            **extra,
        }
    )


def d16_tokens(config: Settings) -> dict[str, str]:
    return {sid: org_fixture.token_for(config, sid) for sid in org_fixture.D16_STAFF_IDS}


async def personal_turn(
    client: httpx.AsyncClient, config: Settings, question: str
) -> tuple[str, str]:
    created = await client.post(f"{C}/conversations", json={})
    url = f"{C}/conversations/{created.json()['id']}"
    body = {"question": question, "selected_ids": [], "mode": "personal"}
    sent = await client.post(url + "/turns", json={**body, "request_id": str(uuid4())})
    assert sent.status_code == 202, sent.text
    await run_worker(config, once=True)
    return url, sent.json()["id"]


@pytest.mark.parametrize("tool", sorted(GRAPH_TOOLS))
async def test_a_graph_tool_pairing_a_visible_object_with_the_canary_names_nothing(
    harbor: Crawl, settings: Settings, tool: str
) -> None:
    host = harbor.visible
    tokens = (*harbor.tokens, CANARY_NAME)

    # Given the tool run as vic, pairing a visible object with the canary object and with an id
    # that never existed
    async def outputs(session: Any) -> list[tuple[str, str]]:
        scope = await vics_scope(session, settings)
        found: list[tuple[str, str]] = []
        for hidden, unknown in zip(
            pairings(tool, host, CANARY_OBJECT), pairings(tool, host, "OBJ-X"), strict=True
        ):
            pair = [await execute_tool(scope, c, GRAPH_TOOLS[tool]) for c in (hidden, unknown)]
            found.append((pair[0].model_dump_json(), pair[1].model_dump_json()))
        return found

    direct = await write(settings, outputs)

    # When vic has the tool pair them while T0004 reads seed-canary, then loses it and asks
    # again for the canary object and for an id that never existed
    config = personal(
        settings,
        assistant_profile_patch=None,
        assistant_profile_overlay=SCRIPTED,
    )
    question = GRAPH_QUESTIONS[tool]
    await access(settings, "grant", "T0004", CANARY_SOURCE)
    async with clients_for(config, d16_tokens(config)) as clients:
        vic = clients["vic"]
        url, cleared = await personal_turn(
            vic, config, question.format(visible=host, named=CANARY_OBJECT)
        )
        shown = await vic.get(f"{url}/turns/{cleared}/trace")
        await access(settings, "revoke", "T0004", CANARY_SOURCE)
        bodies = {
            "conversation": await vic.get(url),
            "trace": await vic.get(f"{url}/turns/{cleared}/trace"),
            "search": await vic.get(f"{C}/conversations/search", params={"q": "path"}),
        }
        probed = [
            await personal_turn(vic, config, question.format(visible=host, named=named))
            for named in (CANARY_OBJECT, "OBJ-X")
        ]
        traces = [await vic.get(f"{u}/turns/{t}/trace") for u, t in probed]
        entries = [(await vic.get(u)).json()["turns"][-1] for u, _ in probed]

    # Then each direct output is the bytes of an unknown id and names nothing of the canary
    assert [hidden == unknown for hidden, unknown in direct] == [True, True]
    assert [o for pair in direct for o in pair if leaked(o, tokens)] == []
    # And the cleared turn's trace named the canary object, yet after revocation no body does
    assert shown.status_code == 200, shown.text
    assert CANARY_OBJECT in shown.text
    assert bodies["trace"].status_code == 404, bodies["trace"].text
    [notice] = bodies["conversation"].json()["turns"]
    assert notice == {"id": cleared, "sequence": 1, "hidden": True, "notice": NOTICE}
    assert {name: leaked(r.text, tokens) for name, r in bodies.items()} == dict.fromkeys(bodies, [])
    # And an uncleared request's trace is the same not-found as one naming an unknown id, and
    # its answer names nothing of the canary
    assert [r.status_code for r in traces] == [404, 404], [r.text for r in traces]
    assert traces[0].content == traces[1].content
    # And the request whose trace names the canary object is the notice (D-16), the other an
    # answer, and neither names anything of the canary
    named, unknown_entry = entries
    assert named == {"id": probed[0][1], "sequence": 1, "hidden": True, "notice": NOTICE}
    assert "hidden" not in unknown_entry
    assert leaked(str(entries), tokens) == []


async def test_counts_drop_by_exactly_the_hidden_records(
    harbor: Crawl, settings: Settings, client_as: Clients
) -> None:
    async def hidden(session: Any) -> tuple[int, int]:
        sources = {"hidden": [CANARY_SOURCE]}
        objects = await session.scalar(
            text("SELECT count(*) FROM ontology_objects WHERE name_source_id = ANY(:hidden)"),
            sources,
        )
        evidence = await session.scalar(
            text("SELECT count(*) FROM evidence WHERE data_source_id = ANY(:hidden)"), sources
        )
        return objects, evidence

    # Given the harbor plant and the stored count of canary objects and evidence
    objects, evidence = await write(settings, hidden)
    query = {"set": {"kind": "base"}, "limit": 1}

    async def totals(reader: httpx.AsyncClient) -> tuple[int, int, int]:
        listed = (await reader.get(f"{C}/objects?limit=1")).json()["total"]
        queried = (await reader.post(f"{C}/object-sets/query", json=query)).json()["total"]
        sources = len((await reader.get(f"{C}/workspace")).json()["evidence"])
        return listed, queried, sources

    # When cara and vic read the totals
    held = await totals(client_as("cara"))
    seen = await totals(client_as("vic"))

    # Then vic's totals are cara's less exactly the canary records
    assert objects >= 1 and evidence >= 1
    assert seen == (held[0] - objects, held[1] - objects, held[2] - evidence)


async def test_entity_totals_and_kpis_drop_by_exactly_the_hidden_objects(
    harbor: Crawl, settings: Settings, client_as: Clients
) -> None:
    cara, vic = client_as("cara"), client_as("vic")
    host_type_id = (await cara.get(f"{C}/objects/{harbor.visible}")).json()["object"]["type_id"]

    async def hidden(session: Any) -> tuple[int, int]:
        sources = {"hidden": [CANARY_SOURCE], "type_id": host_type_id}
        objects = await session.scalar(
            text(
                "SELECT count(*) FROM ontology_objects "
                "WHERE name_source_id = ANY(:hidden) AND type_id = :type_id"
            ),
            sources,
        )
        links = await session.scalar(
            text(
                "SELECT count(*) FROM ontology_links AS l WHERE l.data_source_id = ANY(:hidden) "
                "OR EXISTS (SELECT 1 FROM ontology_objects AS o "
                "WHERE o.id IN (l.source_id, l.target_id) AND o.name_source_id = ANY(:hidden))"
            ),
            {"hidden": [CANARY_SOURCE]},
        )
        return objects, links

    # Given the harbor plant and the stored count of canary-named host objects and hidden links
    objects, links = await write(settings, hidden)

    async def totals(reader: httpx.AsyncClient) -> tuple[int, int, int]:
        query = {"type_id": host_type_id, "per_page": 10}
        total = (await reader.post(f"{C}/entities/query", json=query)).json()["total"]
        kpis = (await reader.get(f"{C}/dashboard/kpis")).json()
        counted = next(t["count"] for t in kpis["types"] if t["type_id"] == host_type_id)
        return total, counted, kpis["links"]

    # When cara and vic read the host type's total and the KPIs
    held = await totals(cara)
    seen = await totals(vic)

    # Then vic's are cara's less exactly the canary records
    assert objects >= 1 and links >= 1
    assert seen == (held[0] - objects, held[1] - objects, held[2] - links)


async def test_the_model_never_receives_canary_data(
    harbor: Crawl, settings: Settings, tmp_path: Path
) -> None:
    requests = tmp_path / "requests.jsonl"
    overlay = tmp_path / "scripted.yml"
    overlay.write_text(
        SCRIPTED.read_text(encoding="utf-8") + f"    config:\n      requests: {requests}\n",
        encoding="utf-8",
    )
    config = personal(
        settings,
        assistant_profile_patch=None,
        assistant_profile_overlay=overlay,
    )

    # Given vic's personal turns over the harbor plant
    async with clients_for(config, d16_tokens(config)) as clients:
        vic = clients["vic"]
        for question in (
            "QA:big_output What do the harbour sources say?",
            "QA:objects Who is in the courier records?",
            "QA:fixture_search records a meeting at the harbour",
        ):
            url, _ = await personal_turn(vic, config, question)
            turn = (await vic.get(url)).json()["turns"][-1]
            assert turn["run"]["status"] == "completed", turn

    # Then no model request carried canary data
    payload = requests.read_text(encoding="utf-8")
    assert payload.count("\n") >= 4
    assert leaked(payload, harbor.tokens) == [], "model prompts carried canary data"

    # When T0004 reads seed-canary and vic asks again
    await access(settings, "grant", "T0004", CANARY_SOURCE)
    async with clients_for(config, d16_tokens(config)) as clients:
        await personal_turn(
            clients["vic"], config, "QA:fixture_search records a meeting at the harbour"
        )

    # Then her prompt carries the canary
    cleared = requests.read_text(encoding="utf-8")[len(payload) :]
    assert CANARY in cleared, "a reader of seed-canary's prompt should carry the canary"


async def test_type_surfaces_leak_nothing(
    harbor: Crawl, client: httpx.AsyncClient, settings: Settings, client_as: Clients
) -> None:
    gil, vic = client_as("gil"), client_as("vic")
    await write(
        settings,
        lambda session: session.execute(
            text(
                "UPDATE ontology_objects SET payload = jsonb_set(jsonb_set(payload, "
                "'{properties}', jsonb_build_object('name', name)), '{property_sources}', "
                "jsonb_build_object('name', 'seed-canary')), "
                "property_sources = jsonb_build_object('name', 'seed-canary') WHERE id = :id"
            ),
            {"id": CANARY_OBJECT},
        ),
    )

    async def change(who: httpx.AsyncClient, request: dict[str, Any]) -> httpx.Response:
        version = (await who.get(f"{C}/workspace")).json()["meta"]["version"]
        return await who.post(
            f"{C}/proposals",
            json={
                "title": "Change a type",
                "action": "change_type",
                "idempotency_key": str(uuid4()),
                "expected_version": version,
                "evidence_ids": [],
                "type_change": request,
            },
        )

    async def approve(request: dict[str, Any]) -> None:
        proposed = await change(client, request)
        assert proposed.status_code == 200, proposed.text
        reviewed = await gil.post(
            f"{C}/proposals/{proposed.json()['id']}/review", json={"decision": "approved"}
        )
        assert reviewed.status_code == 200, reviewed.text

    # Given a value type of three-letter codes, required of the canary object's type's names,
    # so that only the canary object violates it
    await approve(
        {
            "subject": "value_type",
            "type_kind": "value",
            "type_id": "code",
            "base_version": 0,
            "reason": "Names are three-letter codes",
            "definition": {
                "id": "code",
                "version": 1,
                "label": "Code",
                "base": "text",
                "pattern": "^[A-Z]{3}$",
            },
        }
    )
    definition = (await client.get(f"{C}/objects/{CANARY_OBJECT}")).json()["definition"]
    coded = {
        **definition,
        "version": definition["version"] + 1,
        "properties": [
            {**p, "value_type": {"id": "code", "version": 1}} if p["name"] == "name" else p
            for p in definition["properties"]
        ],
    }
    await approve(
        {
            "subject": "object_type",
            "type_kind": "object",
            "type_id": definition["id"],
            "base_version": definition["version"],
            "reason": "Limit names",
            "definition": coded,
        }
    )
    flagged = {"set": {"kind": "base", "violations": True}, "limit": 50}
    held = (await client.post(f"{C}/object-sets/query", json=flagged)).json()
    assert CANARY_OBJECT in [o["id"] for o in held["items"]]
    relabel = {
        "subject": "object_type",
        "type_kind": "object",
        "type_id": definition["id"],
        "base_version": coded["version"],
        "reason": "Relabel",
        "definition": {**coded, "version": coded["version"] + 1, "label": "Renamed"},
    }

    async def surfaces(who: httpx.AsyncClient) -> dict[str, httpx.Response]:
        return {
            "types": await who.get(f"{C}/types"),
            "preview": await who.post(f"{C}/types/preview", json=relabel),
            "set": await who.post(f"{C}/object-sets/query", json=flagged),
        }

    # When vic proposes a relabel and reads the type surfaces
    proposed = await change(vic, relabel)
    assert proposed.status_code == 200, proposed.text
    seen = await surfaces(vic)
    proposals = await vic.get(f"{C}/workspace")

    # Then none names the canary, and she counts no violation
    for name, response in [*seen.items(), ("proposals", proposals)]:
        assert response.status_code == 200, (name, response.text)
        assert leaked(response.text, harbor.tokens) == [], name
    assert CANARY_OBJECT not in [o["id"] for o in seen["set"].json()["items"]]
    assert CANARY_OBJECT not in seen["preview"].text

    # And once the canary object is deleted, the log names nothing and the surfaces don't move
    await write(
        settings,
        lambda session: delete_records(
            session, "object", [CANARY_OBJECT], Cause("test", "setup", "gone")
        ),
    )
    log = await vic.get(f"{C}/action-types/change_type/log")
    assert log.status_code == 200, log.text
    assert leaked(log.text, harbor.tokens) == []
    gone = await surfaces(vic)
    for name in ("preview", "set"):
        assert gone[name].content == seen[name].content, name


async def test_reviewing_a_visible_proposal_returns_no_hidden_impact(
    harbor: Crawl, settings: Settings, client_as: Clients
) -> None:
    ana, ben = client_as("ana"), client_as("ben")
    await write(
        settings,
        lambda session: session.execute(
            text(
                "UPDATE ontology_objects SET payload = jsonb_set(jsonb_set(payload, "
                "'{properties}', jsonb_build_object('name', name)), '{property_sources}', "
                "jsonb_build_object('name', 'seed-canary')), "
                "property_sources = jsonb_build_object('name', 'seed-canary') WHERE id = :id"
            ),
            {"id": CANARY_OBJECT},
        ),
    )

    async def propose(request: dict[str, Any]) -> dict[str, Any]:
        version = (await ana.get(f"{C}/workspace")).json()["meta"]["version"]
        response = await ana.post(
            f"{C}/proposals",
            json={
                "title": "Change",
                "action": "change_type",
                "idempotency_key": str(uuid4()),
                "expected_version": version,
                "evidence_ids": [],
                "type_change": request,
            },
        )
        assert response.status_code == 200, response.text
        return response.json()

    # Given ana's approved code value type, and her type change made while T0003 read the root
    # source and seed-canary, whose stored impact names the canary object
    await access(settings, "grant", "T0003", "T0001")
    await access(settings, "grant", "T0003", CANARY_SOURCE)
    code = await propose(
        {
            "subject": "value_type",
            "type_kind": "value",
            "type_id": "code",
            "base_version": 0,
            "reason": "Codes",
            "definition": {
                "id": "code",
                "version": 1,
                "label": "Code",
                "base": "text",
                "pattern": "^[A-Z]{3}$",
            },
        }
    )
    reviewed = await ben.post(f"{C}/proposals/{code['id']}/review", json={"decision": "approved"})
    assert reviewed.status_code == 200, reviewed.text
    definition = (await ana.get(f"{C}/objects/{CANARY_OBJECT}")).json()["definition"]
    coded = await propose(
        {
            "subject": "object_type",
            "type_kind": "object",
            "type_id": definition["id"],
            "base_version": definition["version"],
            "reason": "Limit names",
            "definition": {
                **definition,
                "version": definition["version"] + 1,
                "properties": [
                    {**p, "value_type": {"id": "code", "version": 1}} if p["name"] == "name" else p
                    for p in definition["properties"]
                ],
            },
        }
    )
    assert CANARY_OBJECT in str(coded["changes"]["type_change"]["impact_at_proposal"])
    await access(settings, "revoke", "T0003", CANARY_SOURCE)

    # When ben, eligible for ana's Team and no reader of seed-canary, rejects it
    reviewed = await ben.post(f"{C}/proposals/{coded['id']}/review", json={"decision": "rejected"})
    log = await ben.get(f"{C}/action-types/change_type/log")

    # Then neither his answer nor the log names the canary
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["changes"]["type_change"]["impact_at_proposal"] is None
    for response in (reviewed, log):
        assert leaked(response.text, harbor.tokens) == []
