"""Task 14: D10 write permissions, and no role vocabulary left in src."""

import inspect
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import httpx
import pytest
from qa_graph import load_qa_graph
from test_approval_paths import (
    HIDDEN_404_PATHS,
    HIGHER,
    IMPORT_PATHS,
    NO_TEAM,
    NOT_FOUND,
    NOT_SET_UP,
    PATHS,
    PROPOSED,
    SETUP_APPROVER,
    PathName,
    action_definition,
    create_dataset,
    decide,
    drafted,
    meta_version,
    ok,
    organization_change,
    prepare,
    propose,
    ready_revision,
    refused,
    revision_decision,
    update_user,
    watcher,
    write,
)

from harbor.config import Settings

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
SRC: Final = Path(__file__).resolve().parents[1] / "src" / "harbor"
LINK: Final = {"link_type": "employed_by", "source": "P2", "target": "O1"}
TYPE_CHANGE: Final = {
    "subject": "object_type",
    "type_kind": "object",
    "type_id": "organization",
    "base_version": 1,
    "status": None,
    "reason": "Record websites",
}
REMOVED_SENTENCES: Final = (
    "Investigator role required",
    "Reviewer role required",
    "Only reviewers activate triggers",
    "Triggers are available to investigators and reviewers",
    "Your role cannot propose",
    "Another reviewer must approve this action",
    "Unapproved revisions require investigator access",
    "Triggers propose as a reviewer",
    "Types that change the graph need a source and a quote",
    "Cancel your own preview or ask a reviewer",
)
ROLE_PATTERNS: Final = (
    re.compile(r"\brequire_editor\b"),
    re.compile(r"\bauth\.Role\b"),
    re.compile(r"from harbor\.auth import[^\n(]*\bRole\b"),
    re.compile(r"from harbor\.auth import \([^)]*\bRole\b[^)]*\)"),
    re.compile(r"\b(user|member|scope)\.role\b"),
    re.compile(r"proposers"),
)
LEGACY_LITERALS: Final = re.compile(r"any_reviewer|other_reviewer")


@dataclass
class Context:
    """What a write needs, made as ana before the write is sent."""

    clients: Clients
    settings: Settings
    found: dict[str, Any]

    async def get(self, name: str) -> Any:
        if name not in self.found:
            self.found[name] = await SETUPS[name](self)
        return self.found[name]


async def dataset(context: Context) -> str:
    return await create_dataset(context.clients("ana"))


async def mapping(context: Context) -> int:
    response = await context.clients("ana").post(
        f"/api/datasets/{await context.get('dataset')}/mappings",
        json={
            "source_id_field": "id",
            "display_name_field": "name",
            "properties": {"country": "country"},
            "request_id": str(uuid4()),
        },
    )
    return int(ok(response, 201)["version"])


async def upload(context: Context) -> str:
    response = await context.clients("ana").post(
        f"/api/datasets/{await context.get('dataset')}/uploads",
        params={"filename": "organizations.csv"},
        content=b"id,name,country\nW1,Wharf Freight,Singapore\n",
        headers={"Content-Type": "text/csv"},
    )
    return str(ok(response, 201)["id"])


async def summary(context: Context) -> str:
    response = await context.clients("ana").post(
        "/api/summaries", json={"name": "Country counts", "request_id": str(uuid4())}
    )
    return str(ok(response, 201)["id"])


async def summary_version(context: Context) -> int:
    response = await context.clients("ana").post(
        f"/api/summaries/{await context.get('summary')}/versions",
        json=await summary_definition(context),
    )
    return int(ok(response, 201)["version"])


async def approved_revision(context: Context) -> str:
    dataset_id, revision = await ready_revision(context.clients("ana"), context.settings, "ana")
    context.found["dataset"] = dataset_id
    response = await context.clients(SETUP_APPROVER["ana"]).post(
        f"/api/datasets/{dataset_id}/revisions/{revision['id']}/approve",
        json=revision_decision(revision),
    )
    return str(ok(response)["id"])


async def dashboard(context: Context) -> str:
    response = await context.clients("ana").post(
        "/api/dashboards", json=await dashboard_body(context)
    )
    return str(ok(response, 201)["dashboard_id"])


async def pipeline(context: Context) -> str:
    response = await context.clients("ana").post(
        "/api/pipelines", json={"name": "Clean names", "request_id": str(uuid4())}
    )
    return str(ok(response, 201)["id"])


SETUPS: Final[dict[str, Callable[[Context], Awaitable[Any]]]] = {
    "dataset": dataset,
    "mapping": mapping,
    "upload": upload,
    "summary": summary,
    "summary_version": summary_version,
    "approved_revision": approved_revision,
    "dashboard": dashboard,
    "pipeline": pipeline,
}


async def summary_definition(context: Context) -> dict[str, Any]:
    return {
        "dataset_id": await context.get("dataset"),
        "group_by": ["country"],
        "measures": [{"op": "count", "name": "Rows"}],
        "request_id": str(uuid4()),
    }


async def dashboard_body(context: Context) -> dict[str, Any]:
    return {"title": "Harbour overview", "panels": [], "request_id": str(uuid4())}


async def version(context: Context) -> int:
    return await meta_version(context.clients("ana"))


@dataclass(frozen=True)
class Write:
    name: str
    method: str
    path: Callable[[Context], Awaitable[str]]
    body: Callable[[Context], Awaitable[Any]]
    success: int
    content: bytes | None = None


def at(template: str, *needs: str) -> Callable[[Context], Awaitable[str]]:
    async def path(context: Context) -> str:
        return template.format(*[await context.get(need) for need in needs], uuid=uuid4())

    return path


def fixed(value: Any) -> Callable[[Context], Awaitable[Any]]:
    async def body(context: Context) -> Any:
        return value() if callable(value) else value

    return body


async def task_proposal(context: Context) -> dict[str, Any]:
    return {
        "title": "Check the shipping manifest",
        "action": "create_task",
        "expected_version": await version(context),
        "idempotency_key": str(uuid4()),
    }


async def type_change_proposal(context: Context) -> dict[str, Any]:
    return {
        "title": "Change organization",
        "action": "change_type",
        "expected_version": await version(context),
        "idempotency_key": str(uuid4()),
        "evidence_ids": [],
        "type_change": {**TYPE_CHANGE, "definition": organization_change()},
    }


async def preview_body(context: Context) -> dict[str, Any]:
    return {
        "upload_id": await context.get("upload"),
        "mapping_version": await context.get("mapping"),
        "expected_version": await version(context),
        "request_id": str(uuid4()),
    }


async def summary_run_body(context: Context) -> dict[str, Any]:
    revision = await context.get("approved_revision")
    return {
        "definition_version": await context.get("summary_version"),
        "input_revision_id": revision,
        "expected_version": await version(context),
        "request_id": str(uuid4()),
    }


async def quality_body(context: Context) -> dict[str, Any]:
    return {
        "name": "Country completeness",
        "request_id": str(uuid4()),
        "checks": [
            {
                "id": "country-required",
                "name": "Country required",
                "kind": "required",
                "property_name": "country",
                "severity": "warning",
            }
        ],
    }


async def dashboard_version(context: Context) -> dict[str, Any]:
    return {**await dashboard_body(context), "expected_version": 1}


def request(definition: Callable[[], dict[str, Any]]) -> Callable[[Context], Awaitable[Any]]:
    async def body(context: Context) -> dict[str, Any]:
        return {"request_id": str(uuid4()), "definition": definition()}

    return body


D10_WRITES: Final = (
    Write("propose", "POST", at("/api/proposals"), task_proposal, 200),
    Write("note", "POST", at("/api/notes"), fixed({"body": "Check the manifest"}), 200),
    Write("conversation", "POST", at("/api/conversations"), fixed({"title": "Questions"}), 201),
    Write(
        "graph_view",
        "PUT",
        at("/api/graph/views/{uuid}"),
        fixed(
            {
                "name": "Northwind",
                "expected_version": 0,
                "state": {"nodes": [{"id": "O1", "x": 20, "y": 40, "pinned": True}]},
            }
        ),
        200,
    ),
    Write(
        "object_set",
        "PUT",
        at("/api/object-sets/saved/{uuid}"),
        fixed({"name": "People", "set": {"kind": "base", "types": ["person"]}}),
        200,
    ),
    Write(
        "run",
        "POST",
        at("/api/runs"),
        fixed({"question": "Who works for Northwind?", "mode": "evidence_search"}),
        202,
    ),
    Write(
        "dataset",
        "POST",
        at("/api/datasets"),
        fixed(
            lambda: {
                "name": "Organizations",
                "kind": "object",
                "type_id": "organization",
                "request_id": str(uuid4()),
            }
        ),
        201,
    ),
    Write(
        "upload",
        "POST",
        at("/api/datasets/{}/uploads?filename=organizations.csv", "dataset"),
        fixed(None),
        201,
        content=b"id,name,country\nW2,Quay Freight,Singapore\n",
    ),
    Write("preview", "POST", at("/api/datasets/{}/previews", "dataset"), preview_body, 202),
    Write(
        "mapping",
        "POST",
        at("/api/datasets/{}/mappings", "dataset"),
        fixed(
            lambda: {
                "source_id_field": "id",
                "display_name_field": "name",
                "properties": {"country": "country"},
                "request_id": str(uuid4()),
            }
        ),
        201,
    ),
    Write(
        "pipeline",
        "POST",
        at("/api/pipelines"),
        fixed(lambda: {"name": "Clean names", "request_id": str(uuid4())}),
        201,
    ),
    Write(
        "pipeline_version",
        "POST",
        at("/api/pipelines/{}/versions", "pipeline"),
        fixed(
            lambda: {
                "steps": [{"op": "trim", "field": "name", "output": "clean_name"}],
                "request_id": str(uuid4()),
            }
        ),
        201,
    ),
    Write(
        "quality_policy",
        "POST",
        at("/api/datasets/{}/quality-policies", "dataset"),
        quality_body,
        201,
    ),
    Write(
        "summary",
        "POST",
        at("/api/summaries"),
        fixed(lambda: {"name": "Country counts", "request_id": str(uuid4())}),
        201,
    ),
    Write(
        "summary_version",
        "POST",
        at("/api/summaries/{}/versions", "summary"),
        summary_definition,
        201,
    ),
    Write(
        "summary_preview",
        "POST",
        at("/api/summaries/{}/runs", "summary"),
        summary_run_body,
        202,
    ),
    Write("dashboard", "POST", at("/api/dashboards"), dashboard_body, 201),
    Write(
        "dashboard_version",
        "POST",
        at("/api/dashboards/{}/versions", "dashboard"),
        dashboard_version,
        201,
    ),
    Write(
        "trigger",
        "POST",
        at("/api/triggers/watch_ana/versions"),
        request(lambda: watcher("watch_ana")),
        201,
    ),
    Write(
        "action_type",
        "POST",
        at("/api/action-types/check_ana/versions"),
        request(lambda: action_definition("check_ana")),
        201,
    ),
    Write(
        "type_change_preview",
        "POST",
        at("/api/types/preview"),
        fixed(lambda: {**TYPE_CHANGE, "definition": organization_change()}),
        200,
    ),
    Write("type_change", "POST", at("/api/proposals"), type_change_proposal, 200),
    Write(
        "object_validate",
        "POST",
        at("/api/objects/validate"),
        fixed(
            {
                "id": "O9",
                "type_id": "organization",
                "name": "Wharf Freight",
                "properties": {"country": "Singapore"},
            }
        ),
        200,
    ),
    Write(
        "link_validate",
        "POST",
        at("/api/links/validate"),
        fixed({"id": "L9", "type_id": "employed_by", "source_id": "P2", "target_id": "O1"}),
        200,
    ),
)


async def send(clients: Clients, settings: Settings, write_: Write, who: str) -> httpx.Response:
    context = Context(clients, settings, {})
    path = await write_.path(context)
    body = await write_.body(context)
    if write_.content is not None:
        return await clients(who).request(
            write_.method, path, content=write_.content, headers={"Content-Type": "text/csv"}
        )
    return await clients(who).request(write_.method, path, json=body)


async def test_zoe_and_ida_are_refused_on_propose(settings: Settings, client_as: Clients) -> None:
    # Given a valid proposal body, as ana would send it
    body = await task_proposal(Context(client_as, settings, {}))

    # When zoe, without a Team, and ida, inactive, propose
    # Then both are refused with their own sentence
    refused(await client_as("zoe").post("/api/proposals", json=body), 403, NO_TEAM)
    refused(await client_as("ida").post("/api/proposals", json=body), 403, NOT_SET_UP)


@pytest.mark.parametrize("write_", D10_WRITES, ids=[w.name for w in D10_WRITES])
async def test_every_d10_write_is_open_to_a_read_only_member(
    settings: Settings, client_as: Clients, write_: Write
) -> None:
    # Given the QA graph and ana, whose Team only reads
    await load_qa_graph(settings)

    # When ana makes this write
    response = await send(client_as, settings, write_, "ana")

    # Then it succeeds
    assert response.status_code == write_.success, response.text


@pytest.mark.parametrize(
    ("write_", "who", "detail"),
    [
        pytest.param(w, who, detail, id=f"{w.name}-{who}")
        for w in D10_WRITES
        for who, detail in (("zoe", NO_TEAM), ("ida", NOT_SET_UP))
    ],
)
async def test_every_d10_write_refuses_users_without_an_active_team(
    settings: Settings, client_as: Clients, write_: Write, who: str, detail: str
) -> None:
    # Given the QA graph and what the write needs, made as ana
    await load_qa_graph(settings)

    # When zoe or ida makes this write
    response = await send(client_as, settings, write_, who)

    # Then it is refused with their own sentence
    refused(response, 403, detail)


async def test_the_admin_flag_grants_no_approval_rights(
    settings: Settings, client_as: Clients
) -> None:
    # Given vic's pending proposal, and ana made a system admin
    await load_qa_graph(settings)
    proposal = await propose(client_as("vic"))
    await write(settings, lambda s: update_user(s, "ana", is_admin=True))
    url = f"/api/proposals/{proposal['id']}/review"

    # When ana approves it, then she is refused as before
    refused(await client_as("ana").post(url, json={"decision": "approved"}), 403, HIGHER)

    # And zoe, an admin without a Team, can neither review nor read the queue
    refused(await client_as("zoe").post(url, json={"decision": "approved"}), 403, NO_TEAM)
    refused(await client_as("zoe").get("/api/review/queue"), 403, NO_TEAM)


OWN_PATHS: Final = tuple(p for p in PATHS if p not in IMPORT_PATHS)


def read_only_params() -> list[Any]:
    params = []
    for member in ("ana", "vic"):
        for path in OWN_PATHS:
            params.append(pytest.param(member, "own", path, id=f"own-{path}-{member}"))
        for path in PATHS:
            params.append(pytest.param(member, "ben", path, id=f"bens-{path}-{member}"))
    return params


@pytest.mark.parametrize(("member", "whose", "path"), read_only_params())
async def test_read_only_members_cannot_decide_on_any_path(
    settings: Settings, client_as: Clients, member: str, whose: str, path: PathName
) -> None:
    # Given an item on this path, the read-only member's own or ben's
    await prepare(settings, path)
    proposer = member if whose == "own" else "ben"
    draft = await drafted(client_as, settings, path, proposer)

    # When the read-only member decides on it
    response = await decide(client_as, draft, member)

    # Then she is refused: her own item as self-approval, ben's as beyond her Team, and ben's
    # revisions and runs, which carry T0002, as not found
    if whose == "own":
        refused(response, 403, PROPOSED)
    elif path in HIDDEN_404_PATHS:
        refused(response, 404, NOT_FOUND[path])
    else:
        refused(response, 403, HIGHER)


@pytest.mark.parametrize("member", ["ana", "vic"])
async def test_read_only_members_deciding_unknown_items_hear_the_capability_answer(
    settings: Settings, client_as: Clients, member: str
) -> None:
    # Given the QA graph and one of ana's datasets
    await load_qa_graph(settings)
    client = client_as(member)
    dataset_id = await create_dataset(client_as("ana"))
    summary_id = str(
        ok(
            await client_as("ana").post(
                "/api/summaries", json={"name": "Counts", "request_id": str(uuid4())}
            ),
            201,
        )["id"]
    )
    activation = {"request_id": str(uuid4()), "version": 1, "expected_active_version": None}
    review = {"decision": "approved"}

    # When the read-only member decides on unknown items of every path
    # Then the routes that check capability first refuse, and the others don't find them
    refused(await client.post(f"/api/proposals/{uuid4()}/review", json=review), 403, HIGHER)
    refused(
        await client.post("/api/action-types/no_such_type/activation", json=activation),
        403,
        HIGHER,
    )
    refused(
        await client.post("/api/triggers/no_such_trigger/activation", json=activation), 403, HIGHER
    )
    for verb in ("approve", "rollback"):
        decision = {"expected_version": 1, "source_sha256": "0" * 64, "acknowledged": True}
        refused(await client.post(f"/api/imports/{uuid4()}/{verb}", json=decision), 403, HIGHER)
    revision = {
        "source_sha256": "0" * 64,
        "mapping_version": 1,
        "preview_digest": "0" * 64,
        "expected_version": 1,
        "request_id": str(uuid4()),
        "acknowledged": True,
    }
    for verb in ("approve", "reject"):
        url = f"/api/datasets/{dataset_id}/revisions/{uuid4()}/{verb}"
        refused(await client.post(url, json=revision), 404, "Revision not found")
    quality = {
        "request_id": str(uuid4()),
        "expected_version": 1,
        "expected_active_version": None,
        "acknowledged": True,
    }
    refused(
        await client.post(f"/api/datasets/{dataset_id}/quality-policies/9/activate", json=quality),
        404,
        "Quality policy version not found",
    )
    run = {
        "definition_version": 1,
        "input_revision_id": "missing",
        "expected_version": 1,
        "definition_sha256": "0" * 64,
        "engine_version": "x",
        "manifest_sha256": None,
        "source_lineage_sha256": None,
        "result_sha256": None,
        "lineage_sha256": None,
        "request_id": str(uuid4()),
        "acknowledged": True,
    }
    for verb in ("approve", "reject"):
        url = f"/api/summaries/{summary_id}/runs/{uuid4()}/{verb}"
        refused(await client.post(url, json=run), 404, "Summary run not found")


def scanned_sources() -> dict[Path, str]:
    found = {}
    for path in sorted(SRC.rglob("*.py")):
        if path.name.startswith("test_"):
            continue
        found[path] = path.read_text(encoding="utf-8")
    return found


def without_the_legacy_upgrade(text: str) -> str:
    from harbor import action_contracts

    upgrade = inspect.getsource(action_contracts.upgrade_definition)
    assert upgrade in text
    kept = text.replace(upgrade, "")
    assignments = [line for line in kept.splitlines() if line.startswith("LEGACY_REVIEW")]
    assert len(assignments) == 1, assignments
    return kept.replace(assignments[0], "")


def test_no_role_vocabulary_is_left_in_src() -> None:
    # Given every source file under src/harbor, the legacy upgrade aside
    sources = scanned_sources()
    contracts = SRC / "action_contracts.py"
    sources[contracts] = without_the_legacy_upgrade(sources[contracts])

    # Then none names the role shim, proposers, the old review policies or a removed sentence
    for path, text in sources.items():
        name = path.relative_to(SRC).as_posix()
        for pattern in ROLE_PATTERNS:
            assert not pattern.search(text), (name, pattern.pattern)
        assert not LEGACY_LITERALS.search(text), name
        for sentence in REMOVED_SENTENCES:
            assert sentence not in text, (name, sentence)

    # And the legacy review literals live only in the upgrade itself
    holders = {
        path.relative_to(SRC).as_posix()
        for path, text in scanned_sources().items()
        if LEGACY_LITERALS.search(text)
    }
    assert holders == {"action_contracts.py"}
