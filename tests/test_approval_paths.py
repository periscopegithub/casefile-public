"""Task 14: who may decide on every approval path, through HTTP with the D16 org (plan D9)."""

import json
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any, Final, Literal
from uuid import uuid4

import anyio
import httpx
import org_fixture
import pytest
from qa_graph import FIXTURE, load_qa_graph
from sqlalchemy import text
from test_chat_backup import restore_settings as restore_settings

from harbor import org_store
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.evidence_files import write_evidence
from harbor.main import create_app
from harbor.maintenance import export_backup, import_backup
from harbor.ontology_contracts import NAME_KEY, ObjectRecord, ObjectType, PropertyAssertion
from harbor.ontology_writes import Cause, add_assertions, create_objects, get_object, pin_value
from harbor.schemas import Evidence, Proposal
from harbor.store import load_workspace, save_workspace
from harbor.trigger_engine import evaluate_triggers
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
PathName = Literal[
    "proposal",
    "type_change",
    "revision_approve",
    "revision_reject",
    "action_type",
    "trigger",
    "quality",
    "summary_approve",
    "summary_reject",
    "import_approve",
    "import_rollback",
]
PATHS: Final[tuple[PathName, ...]] = (
    "proposal",
    "type_change",
    "revision_approve",
    "revision_reject",
    "action_type",
    "trigger",
    "quality",
    "summary_approve",
    "summary_reject",
    "import_approve",
    "import_rollback",
)
IMPORT_PATHS: Final = ("import_approve", "import_rollback")
HIDDEN_404_PATHS: Final = (
    "revision_approve",
    "revision_reject",
    "summary_approve",
    "summary_reject",
)

PROPOSED: Final = "You proposed this change"
CANNOT_APPROVE: Final = "Your Team can't approve changes"
HIGHER: Final = "Only a higher Team or a global approver can approve this change"
CANNOT_READ_ALL: Final = "You can't read every record or document this change touches"
NO_TEAM: Final = "Ask a system admin to assign you to a Team."
NOT_SET_UP: Final = "Your account isn't set up in Ontograph. Ask a system admin."
CANCEL_REFUSED: Final = "Cancel your own preview or ask an approver"
FUTURE_DATE: Final = "The source date can't be in the future"
REPLAYED: Final = "Request ID already used for another activation"
NOT_FOUND: Final[dict[str, str]] = {
    "proposal": "Proposal not found",
    "type_change": "Proposal not found",
    "revision_approve": "Revision not found",
    "revision_reject": "Revision not found",
    "summary_approve": "Summary run not found",
    "summary_reject": "Summary run not found",
    "quality": "Quality policy version not found",
    "import_approve": "Import batch not found",
    "import_rollback": "Import batch not found",
}
INTEL_LABEL: Final = "Intel unit Singapore APAC (T0003)"
ROOT_LABEL: Final = "Head office Global Global (T0001)"
QUOTE: Final = "works for Northwind Trading"
INTEL_ONLY_TEXT: Final = "Ada Lim met the Intel unit's informant at the harbour."
INTEL_ONLY_QUOTE: Final = "met the Intel unit's informant"
# Who approves a proposer's input revision or staged import before the decision under test.
SETUP_APPROVER: Final = {
    "ana": "ben",
    "vic": "cara",
    "ben": "cara",
    "cara": "gil",
    "gil": "cara",
    "hal": "cara",
}
SAMPLES: Final = (
    ("ana", "ben", 200, None),
    ("ana", "vic", 403, HIGHER),
    ("gil", "hal", 403, HIGHER),
    ("gil", "cara", 200, None),
)
IMPORT_SAMPLES: Final = (
    ("ben", "cara", 200, None),
    ("ben", "vic", 403, HIGHER),
    ("gil", "hal", 403, HIGHER),
    ("gil", "cara", 200, None),
)
ORGANIZATION: Final = {"object_type": "organization", "name": "Harbour Logistics"}


@dataclass(frozen=True, slots=True)
class Draft:
    path: PathName
    proposer: str
    url: str  # where the decision is posted
    body: dict[str, Any]
    item: str  # the proposal, revision, action type, trigger, run or batch id
    parent: str = ""  # the dataset id (revisions, quality) or the summary id (runs)


@asynccontextmanager
async def d16_clients(settings: Settings) -> AsyncIterator[Clients]:
    """A client per D16 staff id on an app of its own, for orgs the org fixture doesn't build."""
    config = org_fixture.development_settings(settings)
    app = create_app(config)
    async with app.router.lifespan_context(app), AsyncExitStack() as stack:
        clients = {
            sid: await stack.enter_async_context(
                httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app),
                    base_url="http://testserver",
                    headers={"Authorization": f"Bearer {org_fixture.token_for(config, sid)}"},
                )
            )
            for sid in org_fixture.D16_STAFF_IDS
        }
        yield clients.__getitem__


async def prepare(settings: Settings, path: PathName) -> None:
    if path not in IMPORT_PATHS:  # an import needs an empty graph
        await load_qa_graph(settings)


def ok(response: httpx.Response, status: int = 200) -> Any:
    assert response.status_code == status, response.text
    return response.json()


def refused(response: httpx.Response, status: int, detail: str) -> None:
    assert (response.status_code, response.json()) == (status, {"detail": detail}), response.text


async def meta_version(client: httpx.AsyncClient) -> int:
    return int(ok(await client.get("/api/workspace"))["meta"]["version"])


async def propose(
    client: httpx.AsyncClient,
    action: str = "create_task",
    *,
    title: str = "Check the shipping manifest",
    parameters: dict[str, str] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    return ok(await send_proposal(client, action, title=title, parameters=parameters, **fields))


async def send_proposal(
    client: httpx.AsyncClient,
    action: str = "create_task",
    *,
    title: str = "Check the shipping manifest",
    parameters: dict[str, str] | None = None,
    **fields: Any,
) -> httpx.Response:
    body: dict[str, Any] = {
        "title": title,
        "action": action,
        "expected_version": await meta_version(client),
        "idempotency_key": str(uuid4()),
        **fields,
    }
    if parameters is not None:
        body["parameters"] = parameters
    return await client.post("/api/proposals", json=body)


def organization_change() -> dict[str, Any]:
    stored = next(
        t
        for t in json.loads(FIXTURE.read_text(encoding="utf-8"))["object_types"]
        if t["id"] == "organization"
    )
    current = ObjectType.model_validate(stored).model_dump(mode="json")
    website = {"name": "website", "label": "Website", "kind": "text", "nullable": True}
    return {
        **current,
        "version": current["version"] + 1,
        "properties": [*current["properties"], website],
    }


async def propose_type_change(client: httpx.AsyncClient) -> dict[str, Any]:
    return await propose(
        client,
        "change_type",
        title="Change organization",
        evidence_ids=[],
        type_change={
            "subject": "object_type",
            "type_kind": "object",
            "type_id": "organization",
            "base_version": 1,
            "definition": organization_change(),
            "status": None,
            "reason": "Record websites",
        },
    )


def organizations_csv(proposer: str) -> bytes:
    return f"id,name,country\n{proposer}-1,{proposer.title()} Freight,Singapore\n".encode()


async def create_dataset(client: httpx.AsyncClient) -> str:
    dataset = ok(
        await client.post(
            "/api/datasets",
            json={
                "name": "Organizations",
                "kind": "object",
                "type_id": "organization",
                "request_id": str(uuid4()),
            },
        ),
        201,
    )
    return str(dataset["id"])


async def queue_preview(client: httpx.AsyncClient, proposer: str) -> tuple[str, dict[str, Any]]:
    dataset_id = await create_dataset(client)
    base = f"/api/datasets/{dataset_id}"
    mapping = ok(
        await client.post(
            f"{base}/mappings",
            json={
                "source_id_field": "id",
                "display_name_field": "name",
                "properties": {"country": "country"},
                "request_id": str(uuid4()),
            },
        ),
        201,
    )
    upload = ok(
        await client.post(
            f"{base}/uploads",
            params={"filename": "organizations.csv"},
            content=organizations_csv(proposer),
            headers={"Content-Type": "text/csv"},
        ),
        201,
    )
    queued = await preview_again(client, dataset_id, upload["id"], mapping["version"])
    return dataset_id, queued


async def preview_again(
    client: httpx.AsyncClient, dataset_id: str, upload_id: str, mapping_version: int
) -> dict[str, Any]:
    return ok(
        await client.post(
            f"/api/datasets/{dataset_id}/previews",
            json={
                "upload_id": upload_id,
                "mapping_version": mapping_version,
                "expected_version": await meta_version(client),
                "request_id": str(uuid4()),
            },
        ),
        202,
    )


async def ready_revision(
    client: httpx.AsyncClient, settings: Settings, proposer: str
) -> tuple[str, dict[str, Any]]:
    dataset_id, queued = await queue_preview(client, proposer)
    await run_worker(settings, once=True)
    revision = ok(await client.get(f"/api/datasets/{dataset_id}/revisions/{queued['id']}"))
    assert revision["status"] == "ready", revision
    return dataset_id, revision


def revision_decision(revision: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_sha256": revision["source_sha256"],
        "mapping_version": revision["mapping_version"],
        "preview_digest": revision["preview_digest"],
        "expected_version": revision["expected_version"],
        "request_id": str(uuid4()),
        "acknowledged": True,
    }


def summary_decision(run: dict[str, Any]) -> dict[str, Any]:
    fields = (
        "definition_version",
        "input_revision_id",
        "expected_version",
        "definition_sha256",
        "engine_version",
        "manifest_sha256",
        "source_lineage_sha256",
        "result_sha256",
        "lineage_sha256",
    )
    return {
        **{name: run[name] for name in fields},
        "request_id": str(uuid4()),
        "acknowledged": True,
    }


def import_decision(batch: dict[str, Any]) -> dict[str, Any]:
    return {
        "expected_version": batch["expected_version"],
        "source_sha256": batch["source_sha256"],
        "acknowledged": True,
    }


def action_definition(action_id: str, **update: Any) -> dict[str, Any]:
    return {
        "id": action_id,
        "label": "Check the file",
        "edits": [{"op": "create_task", "title": "Check the file"}],
        **update,
    }


def watcher(trigger_id: str) -> dict[str, Any]:
    return {
        "id": trigger_id,
        "label": "Nationality changes",
        "watch": {"kind": "base", "types": ["person"]},
        "condition": {"kind": "property_changed", "properties": ["nationality"]},
        "effect": {"action": "create_task", "title": "Recheck the nationality", "parameters": {}},
    }


def activation(version: int | None = 1, expected: int | None = None) -> dict[str, Any]:
    return {"request_id": str(uuid4()), "version": version, "expected_active_version": expected}


async def save_action_type(client: httpx.AsyncClient, definition: dict[str, Any]) -> None:
    ok(
        await client.post(
            f"/api/action-types/{definition['id']}/versions",
            json={"request_id": str(uuid4()), "definition": definition},
        ),
        201,
    )


async def save_trigger(client: httpx.AsyncClient, trigger_id: str) -> None:
    ok(
        await client.post(
            f"/api/triggers/{trigger_id}/versions",
            json={"request_id": str(uuid4()), "definition": watcher(trigger_id)},
        ),
        201,
    )


async def summary_run(
    clients: Clients,
    settings: Settings,
    proposer: str,
    *,
    worker: bool = True,
    setup_approver: str | None = None,
) -> tuple[str, dict[str, Any]]:
    client = clients(proposer)
    dataset_id, revision = await ready_revision(client, settings, proposer)
    approver = clients(setup_approver or SETUP_APPROVER[proposer])
    ok(
        await approver.post(
            f"/api/datasets/{dataset_id}/revisions/{revision['id']}/approve",
            json=revision_decision(revision),
        )
    )
    summary = ok(
        await client.post(
            "/api/summaries", json={"name": "Country counts", "request_id": str(uuid4())}
        ),
        201,
    )
    version = ok(
        await client.post(
            f"/api/summaries/{summary['id']}/versions",
            json={
                "dataset_id": dataset_id,
                "group_by": ["country"],
                "measures": [{"op": "count", "name": "Rows"}],
                "request_id": str(uuid4()),
            },
        ),
        201,
    )
    run = await queue_summary(client, summary["id"], version["version"], revision["id"])
    if worker:
        await run_worker(settings, once=True)
        run = ok(await client.get(f"/api/summaries/{summary['id']}/runs/{run['id']}"))
        assert run["status"] == "ready", run
    return str(summary["id"]), run


async def queue_summary(
    client: httpx.AsyncClient, summary_id: str, version: int, revision_id: str
) -> dict[str, Any]:
    return ok(
        await client.post(
            f"/api/summaries/{summary_id}/runs",
            json={
                "definition_version": version,
                "input_revision_id": revision_id,
                "expected_version": await meta_version(client),
                "request_id": str(uuid4()),
            },
        ),
        202,
    )


async def stage(client: httpx.AsyncClient) -> dict[str, Any]:
    return ok(await client.post("/api/imports/preview"))


async def drafted(
    clients: Clients,
    settings: Settings,
    path: PathName,
    proposer: str,
    *,
    setup_approver: str | None = None,
) -> Draft:
    """The item of this path, drafted by the proposer."""
    client = clients(proposer)
    setup_approver = setup_approver or SETUP_APPROVER[proposer]
    match path:
        case "proposal":
            proposal = await propose(client)
            body = {"decision": "approved"}
            return Draft(
                path, proposer, f"/api/proposals/{proposal['id']}/review", body, proposal["id"]
            )
        case "type_change":
            proposal = await propose_type_change(client)
            body = {"decision": "approved"}
            return Draft(
                path, proposer, f"/api/proposals/{proposal['id']}/review", body, proposal["id"]
            )
        case "revision_approve" | "revision_reject":
            dataset_id, revision = await ready_revision(client, settings, proposer)
            verb = "approve" if path == "revision_approve" else "reject"
            url = f"/api/datasets/{dataset_id}/revisions/{revision['id']}/{verb}"
            return Draft(
                path, proposer, url, revision_decision(revision), revision["id"], dataset_id
            )
        case "action_type":
            action_id = f"check_{proposer}"
            await save_action_type(client, action_definition(action_id))
            url = f"/api/action-types/{action_id}/activation"
            return Draft(path, proposer, url, activation(), action_id)
        case "trigger":
            trigger_id = f"watch_{proposer}"
            await save_trigger(client, trigger_id)
            url = f"/api/triggers/{trigger_id}/activation"
            return Draft(path, proposer, url, activation(), trigger_id)
        case "quality":
            dataset_id = await create_dataset(client)
            policy = ok(
                await client.post(
                    f"/api/datasets/{dataset_id}/quality-policies",
                    json={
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
                    },
                ),
                201,
            )
            url = f"/api/datasets/{dataset_id}/quality-policies/{policy['version']}/activate"
            body = {
                "request_id": str(uuid4()),
                "expected_version": await meta_version(client),
                "expected_active_version": None,
                "acknowledged": True,
            }
            return Draft(path, proposer, url, body, str(policy["version"]), dataset_id)
        case "summary_approve" | "summary_reject":
            summary_id, run = await summary_run(
                clients, settings, proposer, setup_approver=setup_approver
            )
            verb = "approve" if path == "summary_approve" else "reject"
            url = f"/api/summaries/{summary_id}/runs/{run['id']}/{verb}"
            return Draft(path, proposer, url, summary_decision(run), run["id"], summary_id)
        case "import_approve":
            batch = await stage(client)
            url = f"/api/imports/{batch['id']}/approve"
            return Draft(path, proposer, url, import_decision(batch), batch["id"])
        case "import_rollback":
            batch = await stage(client)
            approved = ok(
                await clients(setup_approver).post(
                    f"/api/imports/{batch['id']}/approve", json=import_decision(batch)
                )
            )
            url = f"/api/imports/{batch['id']}/rollback"
            return Draft(path, proposer, url, import_decision(approved), batch["id"])
        case _:
            raise AssertionError(path)


async def decide(
    clients: Clients, draft: Draft, decider: str, *, decision: str | None = None
) -> httpx.Response:
    """The decider's decision; every attempt gets a request id of its own."""
    body = dict(draft.body)
    if "request_id" in body:
        body["request_id"] = str(uuid4())
    if decision is not None:
        body["decision"] = decision
    return await clients(decider).post(draft.url, json=body)


async def state(clients: Clients, draft: Draft) -> tuple[int, object]:
    """The workspace version and the item's state, as cara (who reads everything) sees them."""
    cara = clients("cara")
    workspace = ok(await cara.get("/api/workspace"))
    match draft.path:
        case "proposal" | "type_change":
            found: object = next(
                p["status"] for p in workspace["proposals"] if p["id"] == draft.item
            )
        case "revision_approve" | "revision_reject":
            found = ok(await cara.get(f"/api/datasets/{draft.parent}/revisions/{draft.item}"))[
                "status"
            ]
        case "action_type":
            found = next(
                e["active_version"]
                for e in ok(await cara.get("/api/action-types"))
                if e["definition"]["id"] == draft.item
            )
        case "trigger":
            found = next(
                (e["status"], e["active_version"])
                for e in ok(await cara.get("/api/triggers"))
                if e["definition"]["id"] == draft.item
            )
        case "quality":
            found = ok(await cara.get(f"/api/datasets/{draft.parent}/quality-policy"))[
                "active_version"
            ]
        case "summary_approve" | "summary_reject":
            found = ok(await cara.get(f"/api/summaries/{draft.parent}/runs/{draft.item}"))["status"]
        case "import_approve" | "import_rollback":
            found = next(
                b["status"] for b in ok(await cara.get("/api/imports")) if b["id"] == draft.item
            )
        case _:
            raise AssertionError(draft.path)
    return int(workspace["meta"]["version"]), found


async def write(settings: Settings, action: Callable[[Any], Any]) -> Any:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return await action(session)
    finally:
        await database.close()


async def update_team_function(session: Any, team_id: str, function: str) -> None:
    record = await org_store.team_record(session, team_id)
    assert record is not None
    await org_store.update_team(
        session, org_fixture.ACTOR, team_id, expected_version=record.version, function=function
    )


async def update_user(session: Any, staff_id: str, **fields: Any) -> None:
    record = await org_store.user_record(session, staff_id)
    assert record is not None
    await org_store.update_user(
        session, org_fixture.ACTOR, staff_id, expected_version=record.version, **fields
    )


async def intel_only_evidence(settings: Settings) -> str:
    """E9, in the "Intel only" source that only T0001 and T0003 read."""

    async def add(session: Any) -> str:
        source = await org_fixture.register_source(
            session, "Intel only", readers=("T0001", "T0003")
        )
        value = Evidence(
            id="E9",
            title="Informant meeting",
            kind="text",
            content=INTEL_ONLY_TEXT,
            occurred_at="2026-03-01",
            data_source_id=source,
            sha256=sha256(INTEL_ONLY_TEXT.encode()).hexdigest(),
        )
        value = value.model_copy(update={"file_sha256": write_evidence(settings.data_dir, value)})
        workspace = await load_workspace(session, locked=True)
        await save_workspace(
            session, workspace.model_copy(update={"evidence": [*workspace.evidence, value]})
        )
        return source

    return await write(settings, add)


async def change_nationality(settings: Settings, value: str) -> None:
    """A displayed nationality change of P1, from a source every Team above ana's reads."""
    cause = Cause("test", "proposal", f"p-{uuid4()}", source_id="seed-spf")

    async def change(session: Any) -> None:
        recount = PropertyAssertion(
            id=f"P1:nationality:{uuid4()}",
            object_id="P1",
            property_name="nationality",
            value=value,
        )
        await add_assertions(session, [recount], cause)
        current = await get_object(session, "P1")
        assert current is not None
        await pin_value(session, "P1", recount.id, current.version, cause)

    await write(settings, change)


async def evaluate(settings: Settings) -> int:
    database = Database(settings)
    try:
        return await evaluate_triggers(database.sessions)
    finally:
        await database.close()


async def trigger_status(clients: Clients, trigger_id: str) -> tuple[str, str | None]:
    entry = next(
        e
        for e in ok(await clients("cara").get("/api/triggers"))
        if e["definition"]["id"] == trigger_id
    )
    return entry["status"], entry["paused_reason"]


async def firing_proposals(clients: Clients, trigger_id: str) -> list[dict[str, Any]]:
    workspace = ok(await clients("cara").get("/api/workspace"))
    return [
        p for p in workspace["proposals"] if (p.get("origin") or {}).get("trigger_id") == trigger_id
    ]


def sample_params() -> list[Any]:
    params = []
    for path in PATHS:
        for proposer, decider, status, detail in (
            IMPORT_SAMPLES if path in IMPORT_PATHS else SAMPLES
        ):
            expected = (status, detail)
            if path in HIDDEN_404_PATHS and (proposer, decider) == ("ana", "vic"):
                # ana's upload, revision and run carry T0003, which T0004 doesn't read
                expected = (404, NOT_FOUND[path])
            params.append(
                pytest.param(
                    path, proposer, decider, expected, id=f"{path}-{decider}-for-{proposer}"
                )
            )
    return params


@pytest.mark.parametrize(("path", "proposer", "decider", "expected"), sample_params())
async def test_each_approval_path_enforces_the_d16_sample(
    settings: Settings,
    client_as: Clients,
    path: PathName,
    proposer: str,
    decider: str,
    expected: tuple[int, str | None],
) -> None:
    # Given the D16 org and the proposer's item on this path
    await prepare(settings, path)
    draft = await drafted(client_as, settings, path, proposer)
    before = await state(client_as, draft)

    # When the decider decides on it
    response = await decide(client_as, draft, decider)

    # Then the D16 table decides, with the exact reason when it refuses
    status, detail = expected
    if detail is None:
        assert response.status_code == status, response.text
    else:
        refused(response, status, detail)
        # And a refused decision changes nothing
        assert await state(client_as, draft) == before


@pytest.mark.parametrize("path", PATHS)
async def test_with_a_read_only_root_hal_approves_gils_items_by_fallback(
    settings: Settings, path: PathName
) -> None:
    # Given the D16 variant whose root Team only reads, so no Team above gil's can approve
    await org_fixture.d16(settings, root_function="read")
    await prepare(settings, path)
    async with d16_clients(settings) as clients:
        # (hal also approves the input revision or batch a summary or rollback needs)
        draft = await drafted(clients, settings, path, "gil", setup_approver="hal")
        before = await state(clients, draft)

        # When cara, of the read-only root above T0005, decides on gil's item
        # Then she is refused because her Team can't approve, and nothing changes
        # (an import batch is never shown to a Team that can't approve, so it hears HIGHER, D-4)
        reason = HIGHER if path in IMPORT_PATHS else CANNOT_APPROVE
        refused(await decide(clients, draft, "cara"), 403, reason)
        assert await state(clients, draft) == before

        # And hal, a global approver, approves it by the fallback rule
        assert (await decide(clients, draft, "hal")).status_code == 200


def own_params() -> list[Any]:
    params = []
    for proposer in ("ana", "ben", "gil"):
        for path in PATHS:
            if proposer == "ana" and path in IMPORT_PATHS:
                continue  # a read-only member can't stage an import
            # ben's Team reads every seed source, so he sees his own import batch (Task 17 D-11)
            params.append(pytest.param(path, proposer, (403, PROPOSED), id=f"{path}-{proposer}"))
    return params


@pytest.mark.parametrize(("path", "proposer", "expected"), own_params())
async def test_nobody_approves_their_own_item_on_any_path(
    settings: Settings,
    client_as: Clients,
    path: PathName,
    proposer: str,
    expected: tuple[int, str],
) -> None:
    # Given the proposer's own item
    await prepare(settings, path)
    draft = await drafted(client_as, settings, path, proposer)
    before = await state(client_as, draft)

    # When the proposer decides on it
    # Then the decision is refused with the self-approval reason
    refused(await decide(client_as, draft, proposer), *expected)
    if path in ("proposal", "type_change"):
        # And rejecting it is refused the same way
        refused(await decide(client_as, draft, proposer, decision="rejected"), *expected)
    assert await state(client_as, draft) == before


async def hidden_and_unknown(
    clients: Clients, settings: Settings, path: PathName
) -> tuple[str, str, dict[str, Any]]:
    """An item vic can't see on this path, the same route for an unknown id, and a body."""
    match path:
        case "proposal":
            hidden = await propose(
                clients("ana"),
                "create_object",
                parameters=ORGANIZATION,
                evidence_ids=["E1"],
                quote=QUOTE,
            )
            body = {"decision": "approved"}
            return (
                f"/api/proposals/{hidden['id']}/review",
                f"/api/proposals/{uuid4()}/review",
                body,
            )
        case "type_change":
            # Whether or not vic sees ana's type change, every reason for vic is the same one
            draft = await drafted(clients, settings, path, "ana")
            return draft.url, f"/api/proposals/{uuid4()}/review", draft.body
        case "import_approve" | "import_rollback":
            draft = await drafted(clients, settings, "import_rollback", "ben")
            verb = "approve" if path == "import_approve" else "rollback"
            return (
                f"/api/imports/{draft.item}/{verb}",
                f"/api/imports/{uuid4()}/{verb}",
                draft.body,
            )
        case "revision_approve" | "revision_reject" | "summary_approve" | "summary_reject":
            draft = await drafted(clients, settings, path, "ana")
            unknown = draft.url.replace(draft.item, str(uuid4()))
            return draft.url, unknown, draft.body
        case _:
            raise AssertionError(path)


@pytest.mark.parametrize(
    "path",
    [
        "proposal",
        "type_change",
        "import_approve",
        "import_rollback",
        "revision_approve",
        "revision_reject",
        "summary_approve",
        "summary_reject",
    ],
)
async def test_a_read_only_member_hears_the_same_answer_for_hidden_and_unknown_items(
    settings: Settings, client_as: Clients, path: PathName
) -> None:
    # Given an item vic can't see on this path
    await prepare(settings, path)
    hidden_url, unknown_url, body = await hidden_and_unknown(client_as, settings, path)
    vic = client_as("vic")

    # When vic decides on it and on an unknown id of the same route
    hidden = await vic.post(hidden_url, json={**body, **refresh(body)})
    unknown = await vic.post(unknown_url, json={**body, **refresh(body)})

    # Then both answers are byte for byte the same
    expected = (404, NOT_FOUND[path]) if path in HIDDEN_404_PATHS else (403, HIGHER)
    refused(hidden, *expected)
    assert (hidden.status_code, hidden.content) == (unknown.status_code, unknown.content)


def refresh(body: dict[str, Any]) -> dict[str, Any]:
    return {"request_id": str(uuid4())} if "request_id" in body else {}


@pytest.mark.parametrize("path", ["action_type", "trigger", "quality"])
async def test_a_read_only_member_deciding_an_unknown_definition_hears_the_routes_answer(
    settings: Settings, client_as: Clients, path: PathName
) -> None:
    # Given ana's saved definition, which every user may see
    await prepare(settings, path)
    draft = await drafted(client_as, settings, path, "ana")
    vic = client_as("vic")
    match path:
        case "action_type" | "trigger":
            kind = "action-types" if path == "action_type" else "triggers"
            # When vic activates an unknown id or an unknown version
            unknown_id = await vic.post(f"/api/{kind}/no_such_thing/activation", json=activation())
            unknown_version = await vic.post(draft.url, json=activation(9))
            # Then both answers are the capability refusal, naming no author
            refused(unknown_id, 403, HIGHER)
            refused(unknown_version, 403, HIGHER)
        case "quality":
            # When vic activates an unknown version of ana's dataset's policy
            url = draft.url.replace("/quality-policies/1/", "/quality-policies/9/")
            response = await vic.post(url, json={**draft.body, **refresh(draft.body)})
            # Then the route's own 404 answers
            refused(response, 404, NOT_FOUND["quality"])
        case _:
            raise AssertionError(path)


async def test_the_read_rule_refuses_ben_when_the_proposal_cites_evidence_t0002_cannot_read(
    settings: Settings, client_as: Clients
) -> None:
    # Given E9 in a source that only T0001 and T0003 read, and ana's proposal citing it
    await load_qa_graph(settings)
    await intel_only_evidence(settings)
    proposal = await propose(
        client_as("ana"),
        "create_object",
        parameters=ORGANIZATION,
        evidence_ids=["E9"],
        quote=INTEL_ONLY_QUOTE,
    )
    url = f"/api/proposals/{proposal['id']}/review"
    approve = {"decision": "approved"}

    # When ben, of the Team above hers, approves it
    # Then the read rule refuses him
    refused(await client_as("ben").post(url, json=approve), 403, CANNOT_READ_ALL)

    # And vic, who can't approve at all, hears the capability refusal
    refused(await client_as("vic").post(url, json=approve), 403, HIGHER)

    # And cara, who reads everything, approves it
    assert (await client_as("cara").post(url, json=approve)).status_code == 200


async def test_anas_approved_link_carries_her_team_source_and_source_date(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's proposal of a link between two records she reads, without proof
    await load_qa_graph(settings)
    proposal = await propose(
        client_as("ana"),
        "create_link",
        title="Ben Tan works for Northwind Trading",
        parameters={"link_type": "employed_by", "source": "P2", "target": "O1"},
        source_date="2026-11-01",
    )

    # Then the proposal records her Team and the source date
    assert proposal["proposer_team_id"] == "T0003"
    assert proposal["source_date"] == "2026-11-01"
    assert proposal["evidence_ids"] == []

    # When ben approves it
    ok(
        await client_as("ben").post(
            f"/api/proposals/{proposal['id']}/review", json={"decision": "approved"}
        )
    )

    # Then ana sees the link, from her Team's source, dated the source date
    detail = ok(await client_as("ana").get("/api/objects/P2"))
    [link] = [
        item
        for item in detail["links"]
        if (item["type_id"], item["source_id"], item["target_id"]) == ("employed_by", "P2", "O1")
    ]
    assert link["data_source_id"] == "T0003"
    assert link["metadata"]["sourceDate"] == "2026-11-01"
    assert detail["source_labels"]["T0003"] == INTEL_LABEL


async def test_the_proposers_team_is_recorded_when_she_proposes(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's link proposal, made while she is in T0003
    await load_qa_graph(settings)
    proposal = await propose(
        client_as("ana"),
        "create_link",
        parameters={"link_type": "employed_by", "source": "P2", "target": "O1"},
    )
    url = f"/api/proposals/{proposal['id']}/review"

    # When ana then moves to T0004
    await write(settings, lambda s: update_user(s, "ana", team_id="T0004"))

    # Then vic, now her Team-mate, is still refused
    refused(await client_as("vic").post(url, json={"decision": "approved"}), 403, HIGHER)

    # And ben still approves it, by rule H over the recorded T0003
    ok(await client_as("ben").post(url, json={"decision": "approved"}))

    # And the link is stamped with the recorded Team
    detail = ok(await client_as("cara").get("/api/objects/P2"))
    [link] = [item for item in detail["links"] if item["target_id"] == "O1"]
    assert link["data_source_id"] == "T0003"


async def test_a_client_supplied_proposer_team_id_is_refused(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana, in T0003
    await load_qa_graph(settings)
    ana = client_as("ana")

    # When she proposes and names a Team herself
    response = await send_proposal(ana, proposer_team_id="T0001")

    # Then the request is refused as an unknown field
    assert response.status_code == 422, response.text
    [problem] = [p for p in response.json()["detail"] if p["loc"] == ["body", "proposer_team_id"]]
    assert problem["type"] == "extra_forbidden"

    # And no proposal is stored
    assert ok(await ana.get("/api/workspace"))["proposals"] == []


async def test_a_source_date_in_the_future_is_refused_and_today_is_accepted(
    settings: Settings, client_as: Clients
) -> None:
    from harbor.action_engine import latest_today
    from harbor.database import now

    ana = client_as("ana")

    # When ana proposes with a source date after the latest today on Earth
    tomorrow = (latest_today() + timedelta(days=1)).isoformat()
    # Then it is refused
    refused(await send_proposal(ana, source_date=tomorrow), 422, FUTURE_DATE)

    # And today's date is accepted
    today = now().date().isoformat()
    dated = await propose(ana, source_date=today)
    assert dated["source_date"] == today

    # And a proposal without a source date stores none
    undated = await propose(ana, title="Check the second manifest")
    stored = next(
        p for p in ok(await ana.get("/api/workspace"))["proposals"] if p["id"] == undated["id"]
    )
    assert "source_date" not in stored
    assert "source_date" not in undated


async def test_proof_is_optional_and_checked_when_present(
    settings: Settings, client_as: Clients
) -> None:
    await load_qa_graph(settings)
    ana, ben = client_as("ana"), client_as("ben")
    link = {"link_type": "employed_by", "source": "P2", "target": "O1"}

    # When ana proposes a link without proof
    # Then it is accepted
    assert (await send_proposal(ana, "create_link", parameters=link)).status_code == 200

    # And a quote that isn't in the cited source is refused
    absent = await send_proposal(
        ana, "create_link", parameters=link, evidence_ids=["E1"], quote="Ben Tan runs Northwind"
    )
    refused(absent, 422, "The quote must appear in the first cited source")

    # And a quote without a cited source is refused
    bare = await send_proposal(ana, "create_link", parameters=link, quote=QUOTE)
    refused(bare, 422, "Quote the cited source")

    # And a cited source without a quote is refused
    unquoted = await send_proposal(ana, "create_link", parameters=link, evidence_ids=["E1"])
    refused(unquoted, 422, "Quote the cited source")

    # And a proof that cites more than one source is refused
    readable = [e["id"] for e in ok(await ana.get("/api/workspace"))["evidence"]]
    assert "E1" in readable and len(readable) > 1, readable
    second = next(i for i in readable if i != "E1")
    several = await send_proposal(
        ana, "create_link", parameters=link, evidence_ids=["E1", second], quote=QUOTE
    )
    refused(several, 422, "Cite only one source")

    # And selecting a candidate value that cites no evidence is accepted without proof
    detail = ok(await ben.get("/api/objects/P1"))
    candidate = next(a for a in detail["assertions"] if a["value"] == "Indonesian")
    selected = await send_proposal(
        ben,
        "select_property_value",
        title="Show the newer nationality",
        target_id="P1",
        evidence_ids=[],
        property_selection={
            "assertion_id": candidate["id"],
            "expected_object_version": detail["object"]["version"],
            "reason": "Prefer the newer record",
        },
    )
    assert selected.status_code == 200, selected.text


async def test_built_in_action_types_need_no_proof_and_carry_no_proposers(
    settings: Settings, client_as: Clients
) -> None:
    await load_qa_graph(settings)
    ana = client_as("ana")

    # When ana lists the action types
    entries = ok(await ana.get("/api/action-types"))

    # Then every built-in needs no proof, is decided by an approver and names no proposers
    builtins = [e for e in entries if e["builtin"]]
    assert builtins
    for entry in builtins:
        definition = entry["definition"]
        assert definition["evidence"] == {"min_sources": 0, "quote_required": False}, definition
        assert definition["review"] == "approver", definition
        assert "proposers" not in definition, definition

    # And a definition naming proposers or a reviewer policy of before is refused
    for extra in ({"proposers": ["investigator"]}, {"review": "any_reviewer"}):
        response = await ana.post(
            "/api/action-types/check_file/versions",
            json={
                "request_id": str(uuid4()),
                "definition": action_definition("check_file", **extra),
            },
        )
        assert response.status_code == 422, (extra, response.text)

    # And a custom type that changes the graph may need no proof
    custom = {
        "id": "add_organization",
        "label": "Add organization",
        "parameters": [{"name": "name", "label": "Name", "kind": "text"}],
        "edits": [{"op": "create_object", "type": "organization", "name": "$name"}],
        "evidence": {"min_sources": 0, "quote_required": False},
    }
    saved = await ana.post(
        "/api/action-types/add_organization/versions",
        json={"request_id": str(uuid4()), "definition": custom},
    )
    assert saved.status_code == 201, saved.text


async def test_an_automatic_task_only_type_is_approved_by_the_system(
    settings: Settings, client_as: Clients
) -> None:
    await load_qa_graph(settings)
    ana, ben = client_as("ana"), client_as("ben")

    # Given ana's task-only type approved automatically, which ben activates
    await save_action_type(ana, action_definition("auto_check", review="automatic"))
    ok(await ben.post("/api/action-types/auto_check/activation", json=activation()))

    # When ana proposes it
    proposal = await propose(ana, "auto_check", title="Check the file now")

    # Then the system approves it, never ana
    assert (proposal["status"], proposal["reviewed_by"]) == ("approved", "automatic")
    audit = ok(await client_as("cara").get("/api/workspace"))["audit"]
    approvals = [
        a for a in audit if a["target_id"] == proposal["id"] and a["operation"] == "action.approved"
    ]
    assert [a["actor"] for a in approvals] == ["automatic"]

    # And an automatic type that changes the graph is refused
    graph_edit = {
        "id": "auto_link",
        "label": "Auto link",
        "parameters": [
            {"name": "source", "label": "From", "kind": "object"},
            {"name": "target", "label": "To", "kind": "object"},
        ],
        "edits": [
            {"op": "create_link", "type": "employed_by", "source": "$source", "target": "$target"}
        ],
        "review": "automatic",
    }
    response = await ana.post(
        "/api/action-types/auto_link/versions",
        json={"request_id": str(uuid4()), "definition": graph_edit},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["path"] == "definition.review"

    # And nobody can take the system's name
    async def automatic_user(session: Any) -> None:
        await org_store.create_user(
            session,
            org_fixture.ACTOR,
            staff_id="automatic",
            display_name="Automatic",
            team_id="T0002",
        )

    with pytest.raises(org_store.OrgError) as reserved:
        await write(settings, automatic_user)
    assert reserved.value.detail == "That staff id is reserved for the system."

    # And the approved proposal is in no queue tab
    for reader in ("ana", "ben", "cara"):
        for tab in ("awaiting", "mine", "all"):
            queue = ok(await client_as(reader).get("/api/review/queue", params={"tab": tab}))
            assert proposal["id"] not in {item["id"] for item in queue["items"]}, (reader, tab)


async def test_legacy_action_type_versions_read_with_the_approver_policy(
    settings: Settings, client_as: Clients, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given a stored version in the shape from before approval eligibility
    legacy = {
        **action_definition("legacy_check"),
        "version": 1,
        "proposers": ["reviewer"],
        "review": "other_reviewer",
    }

    async def insert(session: Any) -> None:
        await session.execute(
            text(
                "INSERT INTO action_type_versions (id, version, request_id, payload, created_by) "
                "VALUES ('legacy_check', 1, 'legacy-check-save', CAST(:payload AS jsonb), 'ana')"
            ),
            {"payload": json.dumps(legacy)},
        )

    await write(settings, insert)

    # When ana reads its versions
    [version] = ok(await client_as("ana").get("/api/action-types/legacy_check/versions"))

    # Then it reads with the approver policy and without proposers
    assert version["review"] == "approver"
    assert "proposers" not in version

    # And an archive whose version carries the legacy keys restores and exports the new shape
    exported = tmp_path / "legacy.json"
    await export_backup(settings, exported)
    envelope = json.loads(exported.read_text(encoding="utf-8"))
    payload = json.loads(envelope["payload"])
    [archived] = [
        v for v in payload["action_type_versions"] if v["definition"]["id"] == "legacy_check"
    ]
    archived["definition"] = legacy
    envelope["payload"] = json.dumps(payload)
    envelope["sha256"] = sha256(envelope["payload"].encode()).hexdigest()
    exported.write_text(json.dumps(envelope), encoding="utf-8")
    await import_backup(restore_settings, exported)
    again = tmp_path / "again.json"
    await export_backup(restore_settings, again)
    restored = json.loads(json.loads(again.read_text(encoding="utf-8"))["payload"])
    [definition] = [
        v["definition"]
        for v in restored["action_type_versions"]
        if v["definition"]["id"] == "legacy_check"
    ]
    assert definition["review"] == "approver"
    assert "proposers" not in definition


async def test_a_trigger_pauses_with_effect_failed_when_its_activator_can_no_longer_approve(
    settings: Settings, client_as: Clients
) -> None:
    await load_qa_graph(settings)
    ana, ben = client_as("ana"), client_as("ben")

    # Given ana's trigger with a task-only effect, which ben activates
    await save_trigger(ana, "watch_first")
    ok(await ben.post("/api/triggers/watch_first/activation", json=activation()))

    # When ben's Team stops approving, and a watched value changes
    await write(settings, lambda s: update_team_function(s, "T0002", "read"))
    await change_nationality(settings, "Thai")
    await evaluate(settings)

    # Then the trigger pauses because its effect can no longer run, and proposes nothing
    assert await trigger_status(client_as, "watch_first") == ("paused", "effect-failed")
    assert await firing_proposals(client_as, "watch_first") == []

    # Given T0002 approving again and a second trigger that ben activates
    await write(settings, lambda s: update_team_function(s, "T0002", "read_approve"))
    await save_trigger(ana, "watch_second")
    ok(await ben.post("/api/triggers/watch_second/activation", json=activation()))

    # When ben is deactivated, and a watched value changes
    await write(settings, lambda s: update_user(s, "ben", active=False))
    await change_nationality(settings, "Vietnamese")
    await evaluate(settings)

    # Then the trigger pauses because its activator is gone
    assert await trigger_status(client_as, "watch_second") == ("paused", "activator-lost")
    assert await firing_proposals(client_as, "watch_second") == []


async def test_an_approval_waits_for_an_org_change_and_decides_on_the_new_tree(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's pending proposal
    await load_qa_graph(settings)
    proposal = await propose(client_as("ana"))
    url = f"/api/proposals/{proposal['id']}/review"
    answers: list[httpx.Response] = []

    async def review() -> None:
        answers.append(await client_as("ben").post(url, json={"decision": "approved"}))

    database = Database(settings)
    try:
        async with database.sessions() as session:
            # Given an org change in progress that makes ben's Team read only
            await update_team_function(session, "T0002", "read")
            with anyio.fail_after(60):
                async with anyio.create_task_group() as group:
                    # When ben reviews the proposal meanwhile
                    group.start_soon(review)
                    await anyio.sleep(0.3)
                    # Then the review waits for the org change
                    assert answers == []
                    await session.commit()
    finally:
        await database.close()

    # And it decides on the new tree
    [answer] = answers
    refused(answer, 403, CANNOT_APPROVE)
    workspace = ok(await client_as("cara").get("/api/workspace"))
    assert (
        next(p for p in workspace["proposals"] if p["id"] == proposal["id"])["status"] == "pending"
    )


async def test_an_org_change_waits_for_an_approval_in_progress(
    settings: Settings, org: org_fixture.Org
) -> None:
    from harbor.action_access import action_access

    finished: list[str] = []

    async def org_change(name: str, change: Callable[[Any], Any]) -> None:
        await write(settings, change)
        finished.append(name)

    for name, change in (
        # A Team change touches no users row, so only the org share lock makes it wait
        ("team", lambda s: update_team_function(s, "T0002", "read")),
        ("user", lambda s: update_user(s, "ben", team_id=None)),
    ):
        database = Database(settings)
        try:
            async with database.sessions() as session:
                # Given ben's decision in progress, holding what action_access locks
                await action_access(session, Identity(id="ben"))
                with anyio.fail_after(60):
                    async with anyio.create_task_group() as group:
                        # When an org change starts meanwhile
                        group.start_soon(org_change, name, change)
                        await anyio.sleep(0.3)
                        # Then it waits for the decision
                        assert name not in finished
                        await session.commit()
        finally:
            await database.close()
        # And it completes once the decision commits
        assert name in finished


async def test_a_restored_proposal_without_a_team_counts_as_the_roots(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's pending proposal stored without a recorded Team, as a restore from before
    # Task 14 leaves it
    await load_qa_graph(settings)
    proposal = await propose(
        client_as("ana"),
        "create_object",
        parameters=ORGANIZATION,
        evidence_ids=["E1"],
        quote=QUOTE,
    )

    async def forget_team(session: Any) -> None:
        workspace = await load_workspace(session, locked=True)
        proposals = []
        for item in workspace.proposals:
            data = item.model_dump(mode="json")
            data.pop("proposer_team_id", None)
            proposals.append(Proposal.model_validate(data))
        await save_workspace(session, workspace.model_copy(update={"proposals": proposals}))

    await write(settings, forget_team)
    url = f"/api/proposals/{proposal['id']}/review"

    # Then the queue labels it with the root Team
    queue = ok(await client_as("gil").get("/api/review/queue", params={"tab": "all"}))
    [item] = [i for i in queue["items"] if i["id"] == proposal["id"]]
    assert item["proposer"] == {"staff_id": "ana", "team_label": ROOT_LABEL}

    # When ben, whose Team is not above the root and doesn't read its source, approves it
    # Then he is refused as for an unknown proposal, since D11 doesn't show it to him
    refused(
        await client_as("ben").post(url, json={"decision": "approved"}), 404, NOT_FOUND["proposal"]
    )

    # And gil, a global approver, approves it
    ok(await client_as("gil").post(url, json={"decision": "approved"}))

    # And its values come from the root source
    database = Database(settings)
    try:
        async with database.sessions() as session:
            ontology = (await load_workspace(session)).ontology
    finally:
        await database.close()
    assert ontology is not None
    created = next(o for o in ontology.objects if o.name == "Harbour Logistics")
    assert created.name_source_id == "T0001"


async def test_an_eligible_approver_who_cannot_see_the_proposal_hears_why_and_others_get_not_found(
    settings: Settings, client_as: Clients
) -> None:
    # Given E9, which only T0001 and T0003 read, cited by cara's and by ana's proposals
    await load_qa_graph(settings)
    await intel_only_evidence(settings)
    cited = {"parameters": ORGANIZATION, "evidence_ids": ["E9"], "quote": INTEL_ONLY_QUOTE}
    caras = await propose(client_as("cara"), "create_object", **cited)
    anas = await propose(client_as("ana"), "create_object", title="Intel organization", **cited)
    ben = client_as("ben")
    approve = {"decision": "approved"}

    # When ben, who can't see either and isn't above cara's Team, reviews cara's proposal
    hidden = await ben.post(f"/api/proposals/{caras['id']}/review", json=approve)
    unknown = await ben.post(f"/api/proposals/{uuid4()}/review", json=approve)

    # Then he gets the same not-found answer as for an unknown id
    refused(hidden, 404, "Proposal not found")
    assert hidden.content == unknown.content

    # And for ana's, which he could approve by rule H, he hears why he can't
    refused(
        await ben.post(f"/api/proposals/{anas['id']}/review", json=approve), 403, CANNOT_READ_ALL
    )


async def test_the_activation_log_names_the_author_and_the_approver(
    settings: Settings, client_as: Clients
) -> None:
    await load_qa_graph(settings)
    ana = client_as("ana")

    # Given ana's version 1, activated by ben and deactivated by cara
    await save_action_type(ana, action_definition("check_ana"))
    ok(await client_as("ben").post("/api/action-types/check_ana/activation", json=activation()))
    ok(
        await client_as("cara").post(
            "/api/action-types/check_ana/activation", json=activation(None, 1)
        )
    )

    # When ana reads the activation log
    log = ok(await ana.get("/api/action-types/check_ana/activations"))

    # Then it names the author and the approver, newest first
    assert [{k: v for k, v in row.items() if k != "at"} for row in log] == [
        {"version": None, "previous_version": 1, "proposed_by": "ana", "approved_by": "cara"},
        {"version": 1, "previous_version": None, "proposed_by": "ana", "approved_by": "ben"},
    ]
    assert all(row["at"] for row in log)

    # And a built-in has an empty log, and an unknown type none
    assert ok(await ana.get("/api/action-types/create_task/activations")) == []
    refused(
        await ana.get("/api/action-types/no_such_type/activations"), 404, "Action type not found"
    )


async def test_cancelling_another_members_preview_needs_an_approver(
    settings: Settings, client_as: Clients
) -> None:
    # Given vic reading ana's Team's source, so that she sees ana's previews
    await load_qa_graph(settings)
    await write(settings, lambda s: org_fixture.grant_source(s, "T0004", "T0003"))
    ana, ben, vic = client_as("ana"), client_as("ben"), client_as("vic")

    # Given ana's queued dataset preview
    dataset_id, queued = await queue_preview(ana, "ana")
    url = f"/api/datasets/{dataset_id}/revisions/{queued['id']}/cancel"

    # When vic cancels it, then she is refused
    refused(await vic.post(url), 403, CANCEL_REFUSED)

    # And ben, who could approve it, cancels it
    assert ok(await ben.post(url))["status"] == "cancelled"

    # And ana cancels her own next preview
    again = await preview_again(ana, dataset_id, queued["upload_id"], queued["mapping_version"])
    own = f"/api/datasets/{dataset_id}/revisions/{again['id']}/cancel"
    assert ok(await ana.post(own))["status"] == "cancelled"

    # Given ana's queued summary preview
    summary_id, run = await summary_run(client_as, settings, "ana", worker=False)
    run_url = f"/api/summaries/{summary_id}/runs/{run['id']}/cancel"

    # Then the same rule holds for it
    refused(await vic.post(run_url), 403, CANCEL_REFUSED)
    assert ok(await ben.post(run_url))["status"] == "cancelled"
    second = await queue_summary(
        ana, summary_id, run["definition_version"], run["input_revision_id"]
    )
    own_run = f"/api/summaries/{summary_id}/runs/{second['id']}/cancel"
    assert ok(await ana.post(own_run))["status"] == "cancelled"


async def test_import_staging_needs_an_approve_capable_team(
    settings: Settings, client_as: Clients
) -> None:
    # When ana, of a read-only Team, stages the import
    # Then she is refused
    refused(await client_as("ana").post("/api/imports/preview"), 403, CANNOT_APPROVE)

    # And ben stages it, and the batch records him
    batch = await stage(client_as("ben"))
    assert batch["created_by"] == "ben"


@pytest.mark.parametrize("path", ["action_type", "trigger", "quality"])
async def test_a_replayed_activation_request_belongs_to_its_actor(
    settings: Settings, client_as: Clients, path: PathName
) -> None:
    # Given ben's activation of ana's version with request id X
    await prepare(settings, path)
    draft = await drafted(client_as, settings, path, "ana")
    first = await client_as("ben").post(draft.url, json=draft.body)
    assert first.status_code == 200, first.text

    # When cara repeats request X
    # Then she is refused
    refused(await client_as("cara").post(draft.url, json=draft.body), 409, REPLAYED)

    # And ben's own repeat replays it
    again = await client_as("ben").post(draft.url, json=draft.body)
    assert again.status_code == 200, again.text


@pytest.mark.parametrize("path", ["action_type", "trigger", "quality"])
async def test_a_replayed_activation_is_judged_again_like_any_decision(
    settings: Settings, client_as: Clients, path: PathName
) -> None:
    # Given ben's activation of ana's version with request id X
    await prepare(settings, path)
    draft = await drafted(client_as, settings, path, "ana")
    first = await client_as("ben").post(draft.url, json=draft.body)
    assert first.status_code == 200, first.text

    # When ana moves to a Team that ben's Team is not above, and ben repeats request X
    await write(settings, lambda s: update_user(s, "ana", team_id="T0004"))
    again = await client_as("ben").post(draft.url, json=draft.body)

    # Then the replay hears the D9 answer, as a new decision would
    refused(again, 403, HIGHER)


async def intel_only_object(settings: Settings) -> None:
    """O9, an organization named in the "Intel only" source that only T0001 and T0003 read."""

    async def add(session: Any) -> None:
        source = await org_fixture.register_source(
            session, "Intel only", readers=("T0001", "T0003")
        )
        name = PropertyAssertion(
            id="O9-name",
            object_id="O9",
            property_name=NAME_KEY,
            value="Harbour Front Holdings",
            data_source_id=source,
        )
        record = ObjectRecord(
            id="O9", type_id="organization", name=name.value, name_source_id=source
        )
        await create_objects(session, [record], Cause("test", "setup", "intel"), candidates=[name])

    await write(settings, add)


async def test_the_read_rule_refuses_ben_a_trigger_that_watches_an_object_t0002_cannot_read(
    settings: Settings, client_as: Clients
) -> None:
    # Given O9, which only T0001 and T0003 read, and ana's trigger watching people linked to it
    await load_qa_graph(settings)
    await intel_only_object(settings)
    ana, ben, cara = client_as("ana"), client_as("ben"), client_as("cara")
    linked = [{"link_type": "employed_by", "object_id": "O9"}]
    definition = watcher("watch_o9")
    definition["watch"] = {**definition["watch"], "linked_to": linked}
    body = {"request_id": str(uuid4()), "definition": definition}
    ok(await ana.post("/api/triggers/watch_o9/versions", json=body), 201)

    # When ben, of the Team above hers, activates it
    # Then the read rule refuses him, and nothing is active
    url = "/api/triggers/watch_o9/activation"
    refused(await ben.post(url, json=activation()), 403, CANNOT_READ_ALL)
    assert await trigger_status(client_as, "watch_o9") == ("inactive", None)

    # And cara, who reads O9 and is above ana, activates it
    ok(await cara.post(url, json=activation()))
    assert (await trigger_status(client_as, "watch_o9"))[0] == "active"


@pytest.mark.parametrize(
    "value", [1762041600, "2026-11-01T00:00:00", "2026-11-1", "01/11/2026", "", True]
)
async def test_a_malformed_source_date_is_refused(
    settings: Settings, client_as: Clients, value: Any
) -> None:
    # When ana proposes with a source date that is not a calendar date YYYY-MM-DD
    response = await send_proposal(client_as("ana"), source_date=value)

    # Then it is refused at the field, and nothing is proposed
    assert response.status_code == 422, response.text
    assert [error["loc"][-1] for error in response.json()["detail"]] == ["source_date"]
    assert ok(await client_as("ana").get("/api/workspace"))["proposals"] == []


async def test_deactivating_a_trigger_with_nothing_active_needs_only_an_approve_capable_team(
    settings: Settings, client_as: Clients
) -> None:
    await load_qa_graph(settings)
    ana, ben = client_as("ana"), client_as("ben")

    # Given ana's trigger, never activated
    await save_trigger(ana, "watch_idle")
    off = activation(None, None)

    # When ana deactivates it, then she is refused, as a read-only member
    refused(await ana.post("/api/triggers/watch_idle/activation", json=off), 403, HIGHER)

    # And ben deactivates it, and it stays inactive
    ok(await ben.post("/api/triggers/watch_idle/activation", json=activation(None, None)))
    assert (await trigger_status(client_as, "watch_idle"))[0] == "inactive"

    # And for an action type with nothing active, the existing answer stays
    await save_action_type(ana, action_definition("check_idle"))
    refused(
        await ben.post("/api/action-types/check_idle/activation", json=activation(None, None)),
        409,
        "That version is already active",
    )


async def test_a_trigger_firing_waits_for_an_org_change_and_pauses_on_the_new_tree(
    settings: Settings, client_as: Clients
) -> None:
    # Given ana's trigger, activated by ben, and a watched change
    await load_qa_graph(settings)
    await save_trigger(client_as("ana"), "watch_wait")
    ok(await client_as("ben").post("/api/triggers/watch_wait/activation", json=activation()))
    await change_nationality(settings, "Thai")
    runs: list[int] = []

    async def fire() -> None:
        runs.append(await evaluate(settings))

    database = Database(settings)
    try:
        async with database.sessions() as session:
            # Given an org change in progress that makes ben's Team read only
            await update_team_function(session, "T0002", "read")
            with anyio.fail_after(60):
                async with anyio.create_task_group() as group:
                    # When the trigger engine runs meanwhile
                    group.start_soon(fire)
                    await anyio.sleep(0.3)
                    # Then it waits for the org change
                    assert runs == []
                    await session.commit()
    finally:
        await database.close()

    # And it pauses the trigger on the new tree, proposing nothing
    assert len(runs) == 1
    assert await trigger_status(client_as, "watch_wait") == ("paused", "effect-failed")
    assert await firing_proposals(client_as, "watch_wait") == []


async def test_pending_and_decided_proposals_from_other_teams_restore_with_their_teams(
    settings: Settings, client_as: Clients, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given ana's pending task proposal and her second one, which ben rejected, both recorded
    # under T0003
    pending = await propose(client_as("ana"))
    decided = await propose(client_as("ana"), title="Check the crew list")
    ok(
        await client_as("ben").post(
            f"/api/proposals/{decided['id']}/review", json={"decision": "rejected"}
        )
    )
    archive = tmp_path / "proposals.json"
    await export_backup(settings, archive)

    # When the backup is restored
    await import_backup(restore_settings, archive)

    # Then the Teams are restored as they were
    teams = []
    for each in (settings, restore_settings):
        database = Database(each)
        try:
            async with database.sessions() as session:
                teams.append(
                    (
                        (await org_store.export_org(session)).teams,
                        (await load_workspace(session, ontology=False)).proposals,
                    )
                )
        finally:
            await database.close()
    (original, _), (restored_teams, restored) = teams
    assert restored_teams == original

    # And both proposals keep their status and their recorded Team
    kept = {p.id: (p.status, p.proposer_team_id) for p in restored}
    assert kept[pending["id"]] == ("pending", "T0003")
    assert kept[decided["id"]] == ("rejected", "T0003")
