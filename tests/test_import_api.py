from typing import Any
from uuid import uuid4

import httpx
import org_fixture
import pytest
from qa_graph import load_qa_graph
from seed_support import SEEDED_LINE, digest_lines, harbor_cli, seed_digest
from sqlalchemy import delete, func, select, text

from harbor.auth import Identity
from harbor.chat_rows import ConversationRow
from harbor.config import Settings
from harbor.database import Database, EvidenceRow, JobRow
from harbor.graph_contracts import GraphViewState
from harbor.graph_views import GraphViewRow
from harbor.import_contracts import ImportBatch
from harbor.import_rows import ExternalIdentityRow
from harbor.ontograph_seed_source import SEED_SOURCE_IDS, SEED_SOURCES, bundled_snapshot
from harbor.ontology_rows import AssertionRow
from harbor.org_rows import DataSourceRow, OrgEventRow, TeamSourceAccessRow
from harbor.org_rules import TEAM_CANNOT_APPROVE
from harbor.schemas import Run, Workspace, WorkspaceMeta, graph_entities, graph_links
from harbor.source_policy import SourcePolicy, visibility_for
from harbor.store import load_workspace, save_workspace

EMPTY_GRAPH = "Import needs an empty graph"
CHANGED = "Workspace changed since preview; create a fresh preview"
EDITED = "Workspace was edited after import; reconcile before rollback"
IN_USE = "Workspace has saved views, conversations or jobs; reconcile before rollback"
PROPOSED = "You proposed this change"
APPROVER = org_fixture.APPROVER_HEADERS
SOURCES_IN_USE = text(
    "SELECT name_source_id FROM ontology_objects "
    "UNION SELECT s.value FROM ontology_objects o, jsonb_each_text(o.property_sources) AS s "
    "UNION SELECT description_source_id FROM ontology_objects "
    "WHERE description_source_id IS NOT NULL AND description_source_id <> '' "
    "UNION SELECT data_source_id FROM ontology_assertions "
    "UNION SELECT data_source_id FROM ontology_links "
    "UNION SELECT data_source_id FROM evidence"
)
WARNINGS = [
    "Synthetic seed export of old Ontograph. Allegations and risk labels are not reviewed "
    "findings.",
    "Original reports and PDFs are absent. Text artifacts contain only the 25 exported Text "
    "contents.",
    "Every value keeps its data source: one of 7 agencies, one of 7 text categories, or "
    "Ontograph seed for the export's own columns.",
    "Teams read seeded values only through the data sources an admin grants them.",
    "Five upstream Case records map to case_record objects.",
    "Realistic names and locations may collide with real people. Review before any public "
    "demonstration.",
]


@pytest.fixture
async def jade(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await save_workspace(
                session,
                Workspace(
                    meta=WorkspaceMeta(title="Operation Jade Dragon", description="Synthetic"),
                    evidence=[],
                    hypotheses=[],
                ),
            )
            await org_fixture.add_member(session, "local-developer", "reviewer")
            await org_fixture.add_member(session, org_fixture.APPROVER, "approver")
            await org_fixture.register_seed_sources(session)
    finally:
        await database.close()


async def seed_readers(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.register_seed_sources(session)
    finally:
        await database.close()


async def rows(settings: Settings, statement: Any) -> list[Any]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return [tuple(row) for row in await session.execute(statement)]
    finally:
        await database.close()


async def same_as_unknown(
    client: httpx.AsyncClient,
    method: str,
    hidden: str,
    unknown: str,
    body: Any = None,
    headers: Any = None,
) -> None:
    first = await client.request(method, hidden, json=body, headers=headers)
    second = await client.request(method, unknown, json=body, headers=headers)
    assert first.status_code == 404, (hidden, first.text)
    assert (first.status_code, first.content) == (second.status_code, second.content)


def decision(batch: ImportBatch) -> dict[str, object]:
    return {
        "expected_version": batch.expected_version,
        "source_sha256": batch.source_sha256,
        "acknowledged": True,
    }


async def workspace(client: httpx.AsyncClient) -> Workspace:
    response = await client.get("/api/workspace")
    assert response.status_code == 200, response.text
    return Workspace.model_validate_json(response.content)


async def count(settings: Settings, model: type[EvidenceRow] | type[ExternalIdentityRow]) -> int:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return await session.scalar(select(func.count()).select_from(model)) or 0
    finally:
        await database.close()


@pytest.mark.anyio
async def test_preview_preserves_the_workspace_and_reconciles_records(
    client: httpx.AsyncClient,
    settings: Settings,
    jade: None,
) -> None:
    # Given the workspace before staging.
    database = Database(settings)
    try:
        async with database.sessions() as session:
            before = await load_workspace(session)
        # When a reviewer requests an import preview.
        response = await client.post("/api/imports/preview")
        # Then exact reconciliation is returned without changing the workspace.
        assert response.status_code == 200, response.text
        report = response.json()
        snapshot = bundled_snapshot()
        assert report["status"] == "ready"
        assert report["counts"] == {
            "objects": 165,
            "links": 200,
            "assertions": 1244,
            "values": 407,
            "link_types": 17,
            "text_artifacts": 25,
            "source_rows": 789,
            "evidence_artifacts": 815,
            "accounted_fields": sum(len(r.values) for r in snapshot.rows),
            "sources": 15,
        }
        assert report["mapping_version"] == "ontograph-seed-v1"
        assert report["warnings"] == WARNINGS
        assert report["errors"] == []
        async with database.sessions() as session:
            assert await load_workspace(session) == before
    finally:
        await database.close()


@pytest.mark.anyio
async def test_viewer_cannot_stage_import(
    client: httpx.AsyncClient, settings: Settings, jade: None
) -> None:
    # Given a viewer: a member without a Team, now that there is no viewer role.
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.revoke_member(session, "local-developer")
        # When the viewer attempts to stage, then the write is forbidden.
        assert (await client.post("/api/imports/preview")).status_code == 403
    finally:
        await database.close()


@pytest.fixture
async def approved(client: httpx.AsyncClient, jade: None) -> ImportBatch:
    preview = await client.post("/api/imports/preview")
    batch = ImportBatch.model_validate(preview.json())
    response = await client.post(
        f"/api/imports/{batch.id}/approve",
        json={
            "expected_version": batch.expected_version,
            "source_sha256": batch.source_sha256,
            "acknowledged": True,
        },
        headers=APPROVER,
    )
    assert response.status_code == 200, response.text
    return ImportBatch.model_validate(response.json())


@pytest.mark.anyio
async def test_an_import_into_the_empty_workspace_loads_the_jade_graph_once(
    client: httpx.AsyncClient, settings: Settings, approver: dict[str, str]
) -> None:
    # Given the empty workspace that harbor init creates.
    before = await workspace(client)
    assert graph_entities(before.ontology) == [] and before.evidence == []
    # And the seed sources, readable by the root and the Approvers Team.
    await seed_readers(settings)
    # When a reviewer previews it and the approver approves the bundled Jade snapshot.
    preview = await client.post("/api/imports/preview")
    assert preview.status_code == 200, preview.text
    batch = ImportBatch.model_validate_json(preview.content)
    response = await client.post(
        f"/api/imports/{batch.id}/approve", json=decision(batch), headers=APPROVER
    )
    assert response.status_code == 200, response.text
    # Then the graph holds its 165 objects and 200 links, under the workspace's own title.
    objects = await client.get("/api/objects", params={"limit": 1})
    assert objects.status_code == 200, objects.text
    assert objects.json()["total"] == 165
    value = await workspace(client)
    assert value.ontology is not None
    assert len(graph_entities(value.ontology)) == 165
    assert len(value.ontology.links) == 200
    assert len(graph_links(value.ontology, {e.id for e in value.evidence})) == 200
    assert value.meta == before.meta.model_copy(update={"version": before.meta.version + 1})
    # And a second preview is refused without staging another batch.
    second = await client.post("/api/imports/preview")
    assert second.status_code == 409, second.text
    assert second.json() == {"detail": EMPTY_GRAPH}
    batches = await client.get("/api/imports")
    assert [b["id"] for b in batches.json()] == [batch.id]


@pytest.mark.anyio
async def test_an_import_needs_the_graph_empty_from_preview_to_approval(
    client: httpx.AsyncClient, settings: Settings, approver: dict[str, str]
) -> None:
    # Given the seed sources, readable by the root and the Approvers Team.
    await seed_readers(settings)
    # And a ready preview, and then a graph that another writer saves at the same version.
    preview = await client.post("/api/imports/preview")
    assert preview.status_code == 200, preview.text
    batch = ImportBatch.model_validate_json(preview.content)
    await load_qa_graph(settings)
    before = await workspace(client)
    assert graph_entities(before.ontology) and before.meta.version == batch.expected_version
    # When the approver approves that preview, or the reviewer asks for a new one.
    approval = await client.post(
        f"/api/imports/{batch.id}/approve", json=decision(batch), headers=APPROVER
    )
    again = await client.post("/api/imports/preview")
    # Then neither loads the snapshot, and the graph and the batch stay as they were.
    assert approval.status_code == 409, approval.text
    assert approval.json() == {"detail": CHANGED}
    assert again.status_code == 409, again.text
    assert again.json() == {"detail": EMPTY_GRAPH}
    assert await workspace(client) == before
    batches = (await client.get("/api/imports")).json()
    assert [(b["id"], b["status"]) for b in batches] == [(batch.id, "ready")]
    assert await count(settings, ExternalIdentityRow) == 0


@pytest.mark.anyio
async def test_approval_repeat_is_idempotent(
    client: httpx.AsyncClient, approved: ImportBatch
) -> None:
    before = (await client.get("/api/workspace")).json()
    response = await client.post(
        f"/api/imports/{approved.id}/approve",
        json={
            "expected_version": approved.expected_version,
            "source_sha256": approved.source_sha256,
            "acknowledged": True,
        },
        headers=APPROVER,
    )
    assert response.status_code == 200
    after = (await client.get("/api/workspace")).json()
    assert after == before
    value = Workspace.model_validate(after)
    assert len(graph_entities(value.ontology)) == 165
    assert len(graph_links(value.ontology, {e.id for e in value.evidence})) == 200
    # 407 attribute candidates, 722 base values and 115 name copies.
    assert len(after["ontology"]["assertions"]) == 1244
    assert sum(a["operation"] == "import.approve" for a in after["audit"]) == 1
    preview = await client.post("/api/imports/preview")
    assert preview.status_code == 409, preview.text
    assert preview.json() == {"detail": EMPTY_GRAPH}


@pytest.mark.anyio
async def test_rollback_right_after_the_import_restores_the_empty_graph(
    client: httpx.AsyncClient, settings: Settings, approved: ImportBatch
) -> None:
    # Given an approved import that nothing has been built on.
    imported = await workspace(client)
    # When the approver rolls it back.
    response = await client.post(
        f"/api/imports/{approved.id}/rollback", json=decision(approved), headers=APPROVER
    )
    # Then its records, evidence and identities are gone, and the graph can be imported again.
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rolled_back"
    value = await workspace(client)
    assert graph_entities(value.ontology) == [] and value.evidence == []
    assert value.ontology is not None and value.ontology.links == []
    assert value.ontology.assertions == []
    assert value.meta.version == imported.meta.version + 1
    assert value.audit[-1].operation == "import.rollback"
    assert await count(settings, EvidenceRow) == 0
    assert await count(settings, ExternalIdentityRow) == 0
    fresh = (await client.post("/api/imports/preview")).json()
    assert fresh["status"] == "ready"
    assert fresh["id"] != approved.id


@pytest.mark.anyio
async def test_later_note_blocks_rollback(client: httpx.AsyncClient, approved: ImportBatch) -> None:
    note = await client.post("/api/notes", json={"body": "Preserve investigator work"})
    assert note.status_code == 200
    response = await client.post(
        f"/api/imports/{approved.id}/rollback",
        json={
            "expected_version": approved.expected_version,
            "source_sha256": approved.source_sha256,
            "acknowledged": True,
        },
        headers=APPROVER,
    )
    assert response.status_code == 409
    assert response.json() == {"detail": EDITED}
    value = await workspace(client)
    assert len(graph_entities(value.ontology)) == 165
    assert value.notes[0].body == "Preserve investigator work"


@pytest.mark.parametrize("record", ["view", "conversation", "job"])
@pytest.mark.anyio
async def test_any_users_saved_view_conversation_or_job_blocks_rollback(
    client: httpx.AsyncClient, settings: Settings, approved: ImportBatch, record: str
) -> None:
    # Given an approved import and one record that another user keeps outside the workspace.
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            match record:
                case "view":
                    state = GraphViewState().model_dump(mode="json")
                    session.add(
                        GraphViewRow(
                            user_id="other-analyst", id="v1", name="Map", version=1, payload=state
                        )
                    )
                case "conversation":
                    session.add(ConversationRow(id="c1", user_id="other-analyst", title="Notes"))
                case "job":
                    run = Run(
                        id="j1",
                        question="Who owns the vessel?",
                        status="completed",
                        mode="evidence_search",
                        created_at="2026-11-04T00:00:00+00:00",
                    )
                    session.add(
                        JobRow(
                            id=run.id,
                            user_id="other-analyst",
                            kind="investigate",
                            status=run.status,
                            payload_json=run.model_dump_json(),
                        )
                    )
    finally:
        await database.close()
    before = await workspace(client)
    # When the approver asks to roll the import back.
    response = await client.post(
        f"/api/imports/{approved.id}/rollback", json=decision(approved), headers=APPROVER
    )
    # Then rollback is refused and everything it would remove stays.
    assert response.status_code == 409, response.text
    assert response.json() == {"detail": IN_USE}
    assert await workspace(client) == before
    assert [b["status"] for b in (await client.get("/api/imports")).json()] == ["approved"]
    assert await count(settings, ExternalIdentityRow) == 165


@pytest.mark.anyio
async def test_admin_connection_tests_do_not_block_rollback(
    client: httpx.AsyncClient, settings: Settings, approved: ImportBatch
) -> None:
    # Given an approved import and a finished administrator connection test.
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            session.add(
                JobRow(id="t1", user_id="local-developer", kind="admin_test", status="completed")
            )
    finally:
        await database.close()
    # When the approver rolls the import back.
    response = await client.post(
        f"/api/imports/{approved.id}/rollback", json=decision(approved), headers=APPROVER
    )
    # Then the connection test does not hold it.
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rolled_back"
    assert graph_entities((await workspace(client)).ontology) == []


@pytest.mark.anyio
async def test_import_routes_refuse_anonymous_users(
    client: httpx.AsyncClient, approved: ImportBatch
) -> None:
    # Given an approved import.
    anonymous = {"Authorization": ""}
    # When its list and its source are read without credentials.
    listed = await client.get("/api/imports", headers=anonymous)
    source = await client.get(f"/api/imports/{approved.id}/source", headers=anonymous)
    # Then both are refused.
    assert listed.status_code == 401, listed.text
    assert source.status_code == 401, source.text


@pytest.mark.anyio
async def test_stale_preview_and_forged_decision_rejected(
    client: httpx.AsyncClient,
    settings: Settings,
    jade: None,
) -> None:
    batch = ImportBatch.model_validate((await client.post("/api/imports/preview")).json())
    payload = {
        "expected_version": batch.expected_version,
        "source_sha256": "0" * 64,
        "acknowledged": True,
    }
    endpoint = f"/api/imports/{batch.id}/approve"
    forged = await client.post(endpoint, json=payload, headers=APPROVER)
    assert forged.status_code == 409
    assert forged.json() == {"detail": "Decision does not match the reviewed batch"}
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            value = await load_workspace(session, locked=True)
            await save_workspace(
                session,
                value.model_copy(
                    update={
                        "meta": value.meta.model_copy(update={"version": value.meta.version + 1}),
                    }
                ),
            )
    finally:
        await database.close()
    payload["source_sha256"] = batch.source_sha256
    stale = await client.post(endpoint, json=payload, headers=APPROVER)
    assert stale.status_code == 409
    assert stale.json() == {"detail": CHANGED}


@pytest.mark.anyio
async def test_explicit_acknowledgement_required(client: httpx.AsyncClient, jade: None) -> None:
    batch = (await client.post("/api/imports/preview")).json()
    response = await client.post(
        f"/api/imports/{batch['id']}/approve",
        json={
            "expected_version": batch["expected_version"],
            "source_sha256": batch["source_sha256"],
            "acknowledged": False,
        },
        headers=APPROVER,
    )
    assert response.status_code == 422


async def seed_rows(settings: Settings) -> list[tuple[str, str]]:
    return await rows(
        settings,
        select(DataSourceRow.id, DataSourceRow.label)
        .where(DataSourceRow.id.like("seed-%"))
        .order_by(DataSourceRow.id),
    )


async def events(settings: Settings) -> list[tuple[str, str]]:
    return await rows(
        settings, select(OrgEventRow.actor, OrgEventRow.kind).order_by(OrgEventRow.id)
    )


async def grants(settings: Settings) -> list[tuple[str, str]]:
    return await rows(
        settings,
        select(TeamSourceAccessRow.team_id, TeamSourceAccessRow.source_id).order_by(
            TeamSourceAccessRow.team_id, TeamSourceAccessRow.source_id
        ),
    )


@pytest.mark.anyio
async def test_the_http_import_and_harbor_seed_store_identical_records(
    client: httpx.AsyncClient, settings: Settings, approved: ImportBatch
) -> None:
    # Given the records an approved HTTP import stored
    imported = await seed_digest(settings)
    covered = await digest_lines(settings)
    # When the import is rolled back and the operator seeds the empty graph instead.
    rolled = await client.post(
        f"/api/imports/{approved.id}/rollback", json=decision(approved), headers=APPROVER
    )
    assert rolled.status_code == 200, rolled.text
    result = await harbor_cli(settings, "seed")
    # Then both paths store the same objects, candidates and links.
    assert result.exit_code == 0, result.output
    assert result.stdout == SEEDED_LINE + "\n"
    assert await seed_digest(settings) == imported
    assert covered == {"ontology_objects": 165, "ontology_assertions": 1244, "ontology_links": 200}
    assert await digest_lines(settings) == covered
    missing = await rows(
        settings,
        select(func.count()).select_from(AssertionRow).where(AssertionRow.data_source_id == ""),
    )
    assert missing == [(0,)]


@pytest.mark.anyio
async def test_the_previewer_proposes_the_import_and_cannot_approve_it(
    client: httpx.AsyncClient, jade: None
) -> None:
    # Given local-developer's preview.
    batch = ImportBatch.model_validate((await client.post("/api/imports/preview")).json())
    assert batch.created_by == "local-developer"
    # When local-developer approves it, and then the helper approver does.
    own = await client.post(f"/api/imports/{batch.id}/approve", json=decision(batch))
    other = await client.post(
        f"/api/imports/{batch.id}/approve", json=decision(batch), headers=APPROVER
    )
    # Then only the other approver's decision applies it.
    assert own.status_code == 403, own.text
    assert own.json() == {"detail": PROPOSED}
    assert other.status_code == 200, other.text


@pytest.mark.anyio
async def test_a_first_preview_registers_the_seed_sources_and_grants_nothing(
    client: httpx.AsyncClient, settings: Settings, approver: dict[str, str]
) -> None:
    # Given a fresh database without any seed source.
    assert await seed_rows(settings) == []
    before_events = await events(settings)
    before_grants = await grants(settings)
    # When local-developer previews the import, twice.
    first = await client.post("/api/imports/preview")
    assert first.status_code == 200, first.text
    batch = ImportBatch.model_validate_json(first.content)
    registered = await events(settings)
    second = await client.post("/api/imports/preview")
    assert second.status_code == 200, second.text
    # Then the first registers the fifteen sources as the previewer and grants none of them.
    assert await seed_rows(settings) == sorted((s.id, s.label) for s in SEED_SOURCES)
    assert registered[len(before_events) :] == [("local-developer", "source.registered")] * 15
    assert await events(settings) == registered
    assert await grants(settings) == before_grants
    # And nobody reads the batch until an admin grants every seed source.
    listed = await client.get("/api/imports")
    assert listed.status_code == 200, listed.text
    assert listed.json() == []
    await same_as_unknown(
        client,
        "POST",
        f"/api/imports/{batch.id}/approve",
        f"/api/imports/{uuid4()}/approve",
        decision(batch),
        APPROVER,
    )
    # When the fifteen are granted to the root and the Approvers Team.
    await seed_readers(settings)
    # Then the previewer lists the batch and the approver applies it.
    assert [b["id"] for b in (await client.get("/api/imports")).json()] == [batch.id]
    applied = await client.post(
        f"/api/imports/{batch.id}/approve", json=decision(batch), headers=APPROVER
    )
    assert applied.status_code == 200, applied.text


@pytest.mark.anyio
async def test_a_staged_batch_is_hidden_from_a_reader_without_every_seed_source(
    client: httpx.AsyncClient, settings: Settings, jade: None
) -> None:
    # Given a staged batch, and the Approvers Team without ICA.
    batch = ImportBatch.model_validate((await client.post("/api/imports/preview")).json())
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            team = await org_fixture.approvers(session)
            assert team is not None
            await org_fixture.revoke_source(session, team.id, "seed-ica")
        async with database.sessions() as session:
            policy = await visibility_for(session, Identity(id=org_fixture.APPROVER))
    finally:
        await database.close()
    assert isinstance(policy, SourcePolicy)
    # When the approver lists, reads and approves it.
    listed = await client.get("/api/imports", headers=APPROVER)
    # Then the batch answers as an unknown one, while local-developer still lists it.
    assert listed.status_code == 200, listed.text
    assert listed.json() == []
    unknown = uuid4()
    for method, suffix, body in (
        ("GET", "source", None),
        ("GET", "canonical", None),
        ("POST", "approve", decision(batch)),
    ):
        await same_as_unknown(
            client,
            method,
            f"/api/imports/{batch.id}/{suffix}",
            f"/api/imports/{unknown}/{suffix}",
            body,
            APPROVER,
        )
    assert [b["id"] for b in (await client.get("/api/imports")).json()] == [batch.id]


@pytest.mark.parametrize("missing", ["seed-ontograph-seed", "seed-osint"])
@pytest.mark.anyio
async def test_approval_refuses_when_a_seed_source_is_missing(
    client: httpx.AsyncClient, settings: Settings, jade: None, missing: str
) -> None:
    # Given a staged batch, and then one seed source gone with its grants.
    batch = ImportBatch.model_validate((await client.post("/api/imports/preview")).json())
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await session.execute(
                delete(TeamSourceAccessRow).where(TeamSourceAccessRow.source_id == missing)
            )
            await session.execute(delete(DataSourceRow).where(DataSourceRow.id == missing))
    finally:
        await database.close()
    endpoint = f"/api/imports/{batch.id}/approve"
    # When the approver approves it, then nothing is applied: without the export's own source the
    # approver still reads the batch and approval is stale (D-10); without an agency nobody reads
    # all fifteen, so "Ontograph seed" reads nothing and the batch answers as unknown (D-8, D-11).
    if missing == "seed-ontograph-seed":
        response = await client.post(endpoint, json=decision(batch), headers=APPROVER)
        assert response.status_code == 409, response.text
        assert response.json() == {"detail": CHANGED}
    else:
        await same_as_unknown(
            client,
            "POST",
            endpoint,
            f"/api/imports/{uuid4()}/approve",
            decision(batch),
            APPROVER,
        )
    assert graph_entities((await workspace(client)).ontology) == []
    assert await count(settings, EvidenceRow) == 0


@pytest.mark.anyio
async def test_imported_values_carry_their_seed_sources(
    client: httpx.AsyncClient, settings: Settings, approved: ImportBatch
) -> None:
    # Given / When an approved import.
    value = await workspace(client)
    assert value.ontology is not None
    # Then every candidate, link and evidence item carries one of the fifteen seed sources.
    assert {a.data_source_id for a in value.ontology.assertions} <= SEED_SOURCE_IDS
    assert {link.data_source_id for link in value.ontology.links} <= SEED_SOURCE_IDS
    assert {item.data_source_id for item in value.evidence} <= SEED_SOURCE_IDS
    assert {row[0] for row in await rows(settings, SOURCES_IN_USE)} == set(SEED_SOURCE_IDS)


@pytest.mark.anyio
async def test_import_state_reports_an_empty_graph_and_who_may_preview(
    client: httpx.AsyncClient, settings: Settings, jade: None
) -> None:
    # Given the empty graph and local-developer in the root Team.
    # When local-developer reads the import state.
    empty = await client.get("/api/imports/state")
    # Then the graph is empty and local-developer may preview.
    assert (empty.status_code, empty.json()) == (
        200,
        {"graph_empty": True, "can_preview": True, "reason": None},
    )
    # When a preview is approved by the helper approver.
    batch = ImportBatch.model_validate((await client.post("/api/imports/preview")).json())
    applied = await client.post(
        f"/api/imports/{batch.id}/approve", json=decision(batch), headers=APPROVER
    )
    assert applied.status_code == 200, applied.text
    # Then the graph holds data.
    held = await client.get("/api/imports/state")
    assert held.status_code == 200, held.text
    assert held.json()["graph_empty"] is False
    # When the helper approver sits in a read-only Team.
    await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
    read_only = await client.get("/api/imports/state", headers=APPROVER)
    # Then it may not preview, with the D9 reason.
    assert (read_only.status_code, read_only.json()) == (
        200,
        {"graph_empty": False, "can_preview": False, "reason": TEAM_CANNOT_APPROVE},
    )


@pytest.mark.anyio
async def test_import_state_hides_unread_records_from_a_member_who_cannot_preview(
    client: httpx.AsyncClient, settings: Settings, jade: None
) -> None:
    # Given an imported graph and the helper approver in a read-only Team without the seed sources.
    batch = ImportBatch.model_validate((await client.post("/api/imports/preview")).json())
    applied = await client.post(
        f"/api/imports/{batch.id}/approve", json=decision(batch), headers=APPROVER
    )
    assert applied.status_code == 200, applied.text
    await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            team = await org_fixture.investigators(session)
            assert team is not None
            for source_id in SEED_SOURCE_IDS:
                await org_fixture.revoke_source(session, team.id, source_id)
    finally:
        await database.close()
    # When that member reads the import state.
    blind = await client.get("/api/imports/state", headers=APPROVER)
    # Then it learns nothing about records it cannot read, while local-developer sees data.
    assert (blind.status_code, blind.json()) == (
        200,
        {"graph_empty": True, "can_preview": False, "reason": TEAM_CANNOT_APPROVE},
    )
    assert (await client.get("/api/imports/state")).json()["graph_empty"] is False


@pytest.mark.anyio
async def test_import_approval_eligibility_matches_the_decision_route(
    client: httpx.AsyncClient, settings: Settings, jade: None
) -> None:
    # Given local-developer's staged batch.
    batch = ImportBatch.model_validate((await client.post("/api/imports/preview")).json())
    path = f"/api/imports/{batch.id}/approval"
    # When its previewer, then the helper approver, ask who may approve it.
    own = await client.get(path)
    other = await client.get(path, headers=APPROVER)
    # Then the previewer proposed it and the approver may approve it.
    assert (own.status_code, own.json()) == (200, {"can_approve": False, "reason": PROPOSED})
    assert (other.status_code, other.json()) == (200, {"can_approve": True, "reason": None})
    # And an unknown batch is not found.
    missing = await client.get(f"/api/imports/{uuid4()}/approval")
    assert (missing.status_code, missing.json()) == (404, {"detail": "Import batch not found"})
    # When the Approvers Team loses one seed source.
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            team = await org_fixture.approvers(session)
            assert team is not None
            await org_fixture.revoke_source(session, team.id, "seed-ica")
    finally:
        await database.close()
    # Then the approver's question answers as an unknown batch.
    await same_as_unknown(client, "GET", path, f"/api/imports/{uuid4()}/approval", None, APPROVER)
