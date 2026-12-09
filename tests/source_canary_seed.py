"""The seed-canary plant of the canary crawl (plan Task 15 step 2; contract D-25, 4.2).

Not a test module, so it raises RuntimeError: pytest does not rewrite its asserts.
"""

from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
from join_api_support import join_decision, join_fixture
from pipeline_support import PIPELINES, PipelineFixture, pipeline_preview, publish_pipeline
from sqlalchemy import select
from test_dataset_support import PREFIX, DatasetFixture, create_people, upload_csv
from test_objects import seed
from test_summary_api_support import SummaryFixture, publish_summary, ready_summary

from harbor.config import Settings
from harbor.database import Database, EvidenceRow
from harbor.dataset_contracts import DatasetRevision, MappingVersion
from harbor.evidence_files import write_payload
from harbor.ids import stable_id
from harbor.ontology_contracts import LinkRecord, ObjectRecord, PropertyAssertion, SourceReference
from harbor.ontology_rows import LinkRow, ObjectRow
from harbor.ontology_writes import Cause, add_assertions, add_links, create_objects
from harbor.pipeline_contracts import Pipeline, PipelineVersion
from harbor.schemas import Evidence, Hypothesis, Note, Task
from harbor.store import load_workspace, save_workspace
from harbor.summary_contracts import Summary, SummaryVersion
from harbor.summary_run_contracts import SummaryRun
from harbor.trigger_engine import evaluate_triggers
from harbor.trigger_rows import TriggerFiringRow
from harbor.worker import run_worker

CANARY: Final = "CANARY-7f3a"
CANARY_SOURCE: Final = "seed-canary"
CANARY_LABEL: Final = "Canary"
CANARY_READERS: Final = ("T0001", "T0005", "T0006")
CANARY_TEXT: Final = f"{CANARY} records a meeting at the harbour."
CANARY_EVIDENCE: Final = f"{CANARY}-E"
CANARY_OBJECT: Final = f"{CANARY}-OBJ"
CANARY_MERGED: Final = f"{CANARY}-OBJ2"
CANARY_NAME: Final = f"{CANARY} courier"
CANARY_VALUE: Final = f"{CANARY}-value"
CANARY_LINK: Final = f"{CANARY}-L"
CANARY_NOTE: Final = f"{CANARY}-N"
CANARY_TASK: Final = f"{CANARY}-T"
CANARY_HYPOTHESIS: Final = f"{CANARY}-H"
ROOT_HYPOTHESIS: Final = "H-root-mixed"
WATCH_ID: Final = "description_watch"
LINKED_WATCH_ID: Final = "courier_watch"
VICS_QUESTION: Final = f"{CANARY} harbour meeting records"
CANARY_ROWS: Final = f"id,name,country\n001,{CANARY} Zed,zz\n002,Bea,us\n".encode()
HIDDEN_ROWS: Final = f"id,name,country\n009,{CANARY} Hidden,yy\n".encode()


@dataclass(frozen=True)
class Planted:
    host_id: str
    merged_into: str
    proposal_id: str
    gils_dashboard: str
    caras_dashboard: str
    graph_panel: str
    conversation: str
    turn_id: str
    view_id: str
    saved_set_id: str
    firing_ids: tuple[str, ...]


@dataclass(frozen=True)
class Lab:
    revision: DatasetRevision
    pending: DatasetRevision
    hidden_upload: str
    summary: SummaryFixture
    run: SummaryRun
    run_id: str
    dashboard_id: str
    panel_id: str
    joined: DatasetRevision
    joined_object: str
    joined_assertion: str


async def write(settings: Settings, action: Any) -> Any:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return await action(session)
    finally:
        await database.close()


def ok(response: httpx.Response, status: int = 200) -> Any:
    if response.status_code != status:
        raise RuntimeError(f"{response.request.url}: {response.status_code} {response.text}")
    return response.json()


async def register_canary(session: Any) -> str:
    source = await org_fixture.register_source(session, CANARY_LABEL, readers=CANARY_READERS)
    if source != CANARY_SOURCE:
        raise RuntimeError(f"The canary source is {source}, not {CANARY_SOURCE}")
    return source


async def access(settings: Settings, op: str, team_id: str, source: str) -> None:
    async def change(session: Any) -> None:
        apply = org_fixture.grant_source if op == "grant" else org_fixture.revoke_source
        await apply(session, team_id, source)

    await write(settings, change)


async def plant_records(session: Any, settings: Settings) -> tuple[str, str]:
    """The canary evidence, two canary objects, a canary value on a visible host and a link."""
    await register_canary(session)
    workspace = await load_workspace(session, locked=True, ontology=False)
    evidence = Evidence(
        id=CANARY_EVIDENCE,
        title=f"{CANARY} report",
        kind="text",
        content=CANARY_TEXT,
        occurred_at="2024-01-01",
        sha256=sha256(CANARY_TEXT.encode()).hexdigest(),
        file_sha256=write_payload(settings.data_dir, CANARY_TEXT.encode()),
        data_source_id=CANARY_SOURCE,
    )
    await save_workspace(
        session, workspace.model_copy(update={"evidence": [*workspace.evidence, evidence]})
    )
    proof = SourceReference(
        evidence_id=CANARY_EVIDENCE,
        version=1,
        sha256=evidence.sha256,
        locator=evidence.locator,
        quote=CANARY,
    )
    link_row = (await session.scalars(select(LinkRow).order_by(LinkRow.id).limit(1))).one()
    host = await session.get(ObjectRow, link_row.source_id)
    if host is None:
        raise RuntimeError("The scenario has no linked object")
    twin = ObjectRecord.model_validate(host.payload)
    sibling = (
        await session.scalars(
            select(ObjectRow)
            .where(ObjectRow.type_id == host.type_id, ObjectRow.id != host.id)
            .order_by(ObjectRow.id)
            .limit(1)
        )
    ).one()
    cause = Cause("test", "setup", "canary", CANARY_SOURCE)
    await create_objects(
        session,
        [
            twin.model_copy(
                update={
                    "id": object_id,
                    "name": name,
                    "source": proof,
                    "name_source_id": "",
                    "property_sources": {},
                    "pinned": {},
                    "properties": {},
                }
            )
            for object_id, name in ((CANARY_OBJECT, CANARY_NAME), (CANARY_MERGED, f"{CANARY} twin"))
        ],
        cause,
    )
    await add_assertions(
        session,
        [
            PropertyAssertion(
                id=CANARY_VALUE,
                object_id=host.id,
                property_name="description",
                value=f"{CANARY} remark",
                source=proof,
                data_source_id=CANARY_SOURCE,
                source_date=date(2026, 6, 1),
            )
        ],
        cause,
    )
    link = LinkRecord.model_validate(link_row.payload)
    await add_links(
        session,
        [
            link.model_copy(
                update={
                    "id": CANARY_LINK,
                    "source_id": CANARY_OBJECT,
                    "target_id": host.id,
                    "evidence_ids": [CANARY_EVIDENCE],
                    "data_source_id": "",
                }
            )
        ],
        cause,
    )
    return host.id, sibling.id


async def plant_families(session: Any) -> None:
    """A canary note, task and hypothesis, and a root hypothesis citing canary and visible items."""
    workspace = await load_workspace(session, locked=True, ontology=False)
    visible = next(e.id for e in workspace.evidence if e.data_source_id != CANARY_SOURCE)
    note = Note.model_validate(
        {
            "id": CANARY_NOTE,
            "body": f"{CANARY} note",
            "author": "cara",
            "created_at": "2026-02-02T00:00:00+00:00",
            "data_source_id": CANARY_SOURCE,
        }
    )
    task = Task.model_validate(
        {
            "id": CANARY_TASK,
            "title": f"{CANARY} task",
            "assigned_to": "cara",
            "data_source_id": CANARY_SOURCE,
        }
    )
    hypotheses = [
        Hypothesis.model_validate(
            {
                "id": CANARY_HYPOTHESIS,
                "title": f"{CANARY} hypothesis",
                "statement": f"{CANARY} courier met the clerk",
                "supporting": [CANARY_EVIDENCE],
                "contradicting": [],
                "data_source_id": CANARY_SOURCE,
            }
        ),
        Hypothesis(
            id=ROOT_HYPOTHESIS,
            title="Mixed support",
            statement="The clerk signed the manifest",
            supporting=[CANARY_EVIDENCE, visible],
            contradicting=[],
        ),
    ]
    await save_workspace(
        session,
        workspace.model_copy(
            update={
                "notes": [*workspace.notes, note],
                "tasks": [*workspace.tasks, task],
                "hypotheses": [*workspace.hypotheses, *hypotheses],
            }
        ),
    )


async def propose(client: httpx.AsyncClient, **fields: Any) -> dict[str, Any]:
    version = ok(await client.get("/api/workspace"))["meta"]["version"]
    return ok(
        await client.post(
            "/api/proposals",
            json={"expected_version": version, "idempotency_key": str(uuid4()), **fields},
        )
    )


async def plant_harbor(client: httpx.AsyncClient, settings: Settings, clients: Any) -> Planted:
    """The harbor plant: the scenario as local-developer, then seed-canary in every family.

    T0004 also reads the root source T0001 here (test setup only), so vic sees the scenario.
    """
    await seed(client, settings)
    await access(settings, "grant", "T0004", "T0001")
    cara, gil, vic = clients("cara"), clients("gil"), clients("vic")
    watch = {
        "id": WATCH_ID,
        "label": "Description watch",
        "watch": {"kind": "base", "types": ["person"]},
        "condition": {"kind": "property_changed", "properties": ["description"]},
        "effect": {"action": "create_task", "title": "Recheck the description", "parameters": {}},
    }
    ok(
        await gil.post(
            f"/api/triggers/{WATCH_ID}/versions",
            json={"request_id": str(uuid4()), "definition": watch},
        ),
        201,
    )
    ok(
        await cara.post(
            f"/api/triggers/{WATCH_ID}/activation",
            json={"request_id": str(uuid4()), "version": 1, "expected_active_version": None},
        )
    )
    host, sibling = await write(settings, lambda session: plant_records(session, settings))
    link_type = (await write(settings, lambda session: session.get(LinkRow, CANARY_LINK))).type_id
    linked = watch | {
        "id": LINKED_WATCH_ID,
        "label": "Courier watch",
        "watch": watch["watch"]
        | {
            "linked_to": [
                {"link_type": link_type, "object_id": CANARY_OBJECT},
                {"link_type": link_type, "object_id": host},
            ]
        },
    }
    ok(
        await cara.post(
            f"/api/triggers/{LINKED_WATCH_ID}/versions",
            json={"request_id": str(uuid4()), "definition": linked},
        ),
        201,
    )
    database = Database(settings)
    try:
        await evaluate_triggers(database.sessions)
    finally:
        await database.close()
    legacy = str(uuid4())

    async def legacy_firing(session: Any) -> list[str]:
        session.add(
            TriggerFiringRow(
                id=legacy,
                trigger_id=WATCH_ID,
                version=1,
                dedupe_key=f"legacy-{legacy}",
                change_seq=1,
                object_id=CANARY_OBJECT,
                outcome="skipped",
                detail="",
            )
        )
        await session.flush()
        rows = await session.scalars(
            select(TriggerFiringRow.id).where(TriggerFiringRow.trigger_id == WATCH_ID)
        )
        return list(rows)

    firings = await write(settings, legacy_firing)
    await write(settings, plant_families)
    proposal = await propose(
        cara,
        title="Follow the courier",
        action="create_task",
        evidence_ids=[CANARY_EVIDENCE],
        quote=CANARY,
    )
    gils = ok(
        await gil.post(
            "/api/dashboards",
            json={"title": f"{CANARY} board", "panels": [], "request_id": str(uuid4())},
        ),
        201,
    )["dashboard_id"]
    panel = str(uuid4())
    caras = ok(
        await cara.post(
            "/api/dashboards",
            json={
                "title": "Harbour people",
                "request_id": str(uuid4()),
                "panels": [
                    {
                        "id": panel,
                        "title": "Courier and host",
                        "kind": "graph_link",
                        "state": {
                            "nodes": [
                                {"id": CANARY_OBJECT, "x": 0, "y": 0},
                                {"id": host, "x": 1, "y": 1},
                            ]
                        },
                    }
                ],
            },
        ),
        201,
    )["dashboard_id"]
    merge = await propose(
        cara,
        title="Same courier",
        action="merge_entities",
        parameters={"target": sibling, "other": CANARY_MERGED},
    )
    ok(await gil.post(f"/api/proposals/{merge['id']}/review", json={"decision": "approved"}))
    await access(settings, "grant", "T0004", CANARY_SOURCE)
    view = str(uuid4())
    ok(
        await vic.put(
            f"/api/graph/views/{view}",
            json={
                "name": "Harbour",
                "expected_version": 0,
                "state": {"nodes": [{"id": CANARY_OBJECT, "x": 0, "y": 0}]},
            },
        )
    )
    saved_set = str(uuid4())
    courier = {"link_type": link_type, "object_id": CANARY_OBJECT}
    saved = ok(
        await vic.put(
            f"/api/object-sets/saved/{saved_set}",
            json={"name": "Harbour links", "set": {"kind": "base", "linked_to": [courier]}},
        )
    )
    if CANARY_OBJECT not in str(saved):
        raise RuntimeError("vic's saved set doesn't name the canary object while she reads it")
    conversation = (
        f"/api/conversations/{ok(await vic.post('/api/conversations', json={}), 201)['id']}"
    )
    sent = ok(
        await vic.post(
            f"{conversation}/turns",
            json={
                "question": VICS_QUESTION,
                "mode": "evidence_search",
                "request_id": str(uuid4()),
            },
        ),
        202,
    )
    await run_worker(settings, once=True)
    await access(settings, "revoke", "T0004", CANARY_SOURCE)
    return Planted(
        host_id=host,
        merged_into=sibling,
        proposal_id=proposal["id"],
        gils_dashboard=gils,
        caras_dashboard=caras,
        graph_panel=panel,
        conversation=conversation,
        turn_id=sent["id"],
        view_id=view,
        saved_set_id=saved_set,
        firing_ids=tuple(firings),
    )


async def retrieved(settings: Settings, turn_id: str) -> list[str]:
    from harbor.chat_rows import ChatTurnRow

    async def read(session: Any) -> list[str]:
        row = await session.get(ChatTurnRow, turn_id)
        return [] if row is None else list(row.retrieved_evidence_ids or [])

    return await write(settings, read)


async def canary_pipeline(client: httpx.AsyncClient) -> PipelineFixture:
    dataset = await create_people(client, CANARY_ROWS)
    pipeline = Pipeline.model_validate(
        ok(await client.post(PIPELINES, json={"name": "Codes", "request_id": str(uuid4())}), 201)
    )
    version = PipelineVersion.model_validate(
        ok(
            await client.post(
                f"{PIPELINES}/{pipeline.id}/versions",
                json={
                    "steps": [
                        {"op": "trim", "field": "country", "output": "trim_country"},
                        {"op": "uppercase", "field": "trim_country", "output": "country_code"},
                    ],
                    "request_id": str(uuid4()),
                },
            ),
            201,
        )
    )
    mapping = MappingVersion.model_validate(
        ok(
            await client.post(
                f"{PREFIX}/{dataset.dataset.id}/mappings",
                json={
                    "source_id_field": "id",
                    "display_name_field": "name",
                    "properties": {"country_code": "country"},
                    "request_id": str(uuid4()),
                },
            ),
            201,
        )
    )
    return PipelineFixture(DatasetFixture(dataset.dataset, mapping, dataset.upload), version)


def row_evidence(revision: DatasetRevision) -> list[str]:
    return [
        stable_id(revision.id, change.source_id, "source")
        for change in revision.changes
        if change.status in {"new", "changed"}
    ]


async def plant_lab(client: httpx.AsyncClient, settings: Settings, clients: Any) -> Lab:
    """The lab plant: gil's (T0005) upload in seed-canary, its run, panel and a join over it.

    T0004 also reads the root source T0001 here (test setup only), so vic reads
    local-developer's datasets, dashboard and join.
    """
    gil, cara = clients("gil"), clients("cara")
    canary = await canary_pipeline(gil)
    reference = await publish_pipeline(
        gil,
        await pipeline_preview(gil, settings, canary),
        headers={"Authorization": cara.headers["Authorization"]},
    )
    summary = Summary.model_validate(
        ok(
            await gil.post(
                "/api/summaries", json={"name": "Country counts", "request_id": str(uuid4())}
            ),
            201,
        )
    )
    definition = SummaryVersion.model_validate(
        ok(
            await gil.post(
                f"/api/summaries/{summary.id}/versions",
                json={
                    "dataset_id": reference.dataset_id,
                    "group_by": ["country"],
                    "measures": [{"op": "count", "name": "Rows"}],
                    "request_id": str(uuid4()),
                },
            ),
            201,
        )
    )
    fixture = SummaryFixture(summary, definition, reference)
    run = await publish_summary(
        gil,
        await ready_summary(gil, settings, fixture),
        headers={"Authorization": cara.headers["Authorization"]},
    )
    panel = str(uuid4())
    dashboard = ok(
        await client.post(
            "/api/dashboards",
            json={
                "title": "Counts",
                "request_id": str(uuid4()),
                "panels": [
                    {
                        "id": panel,
                        "title": "Counts",
                        "kind": "summary_table",
                        "summary_id": run.summary_id,
                        "run_id": run.id,
                    }
                ],
            },
        ),
        201,
    )["dashboard_id"]
    hidden = await upload_csv(gil, canary.dataset.dataset, HIDDEN_ROWS)
    version = ok(await gil.get("/api/workspace"))["meta"]["version"]
    pending = DatasetRevision.model_validate(
        ok(
            await gil.post(
                f"{PREFIX}/{reference.dataset_id}/previews",
                json={
                    "upload_id": hidden.id,
                    "mapping_version": reference.mapping_version,
                    "expected_version": version,
                    "request_id": str(uuid4()),
                },
            ),
            202,
        )
    )
    await run_worker(settings, once=True)
    pending = DatasetRevision.model_validate(
        ok(await gil.get(f"{PREFIX}/{pending.dataset_id}/revisions/{pending.id}"))
    )
    joining = await join_fixture(client, reference)
    preview = await pipeline_preview(client, settings, joining)
    joined = DatasetRevision.model_validate(
        ok(
            await client.post(
                f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve",
                json=join_decision(preview).model_dump(mode="json"),
                headers=org_fixture.APPROVER_HEADERS,
            )
        )
    )
    joined_object = stable_id(joined.dataset_id, "a1")
    detail = ok(await client.get(f"/api/objects/{joined_object}"))
    assertion = next(a["id"] for a in detail["assertions"] if a["property_name"] == "country")
    moved = [*row_evidence(reference), *row_evidence(pending)]

    async def hide(session: Any) -> None:
        stored = set(await session.scalars(select(EvidenceRow.id).where(EvidenceRow.id.in_(moved))))
        await org_fixture.move_to_source(session, "evidence", sorted(stored), CANARY_SOURCE)
        await org_fixture.move_to_source(
            session, "upload", [reference.upload_id, hidden.id], CANARY_SOURCE
        )

    await write(settings, register_canary)
    await write(settings, hide)
    await access(settings, "grant", "T0004", "T0001")
    return Lab(
        revision=reference,
        pending=pending,
        hidden_upload=hidden.id,
        summary=fixture,
        run=run,
        run_id=run.id,
        dashboard_id=dashboard,
        panel_id=panel,
        joined=joined,
        joined_object=joined_object,
        joined_assertion=assertion,
    )


async def plant_imports(client: httpx.AsyncClient) -> dict[str, Any]:
    """A staged seed batch, visible only to readers of every seed source (Task 17 D-11)."""
    return ok(await client.post("/api/imports/preview"))
