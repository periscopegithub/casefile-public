from collections.abc import AsyncIterator
from typing import Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy import select
from test_import_api import approved as approved
from test_import_api import jade as jade

from harbor.config import Settings
from harbor.database import Database
from harbor.graph_contracts import GraphNodePosition, GraphView, GraphViewState, SaveGraphView
from harbor.import_contracts import ImportBatch, ImportDecision
from harbor.import_preview import stage_import
from harbor.import_rows import ExternalIdentityRow, ImportBatchRow
from harbor.ontograph_seed_source import bundled_snapshot, parse_snapshot
from harbor.schemas import Workspace, graph_entities
from harbor.store import load_workspace

BASE: Final = "/api"
pytestmark = pytest.mark.anyio


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    connection = Database(settings)
    try:
        yield connection
    finally:
        await connection.close()


def decision(batch: ImportBatch) -> ImportDecision:
    return ImportDecision(
        source_sha256=batch.source_sha256,
        expected_version=batch.expected_version,
        acknowledged=True,
    )


@pytest.mark.usefixtures("jade")
async def test_approval_denied_when_reviewer_role_is_revoked_after_preview(
    client: httpx.AsyncClient,
    database: Database,
) -> None:
    # Given: a valid preview followed by revocation of reviewer privileges.
    preview = await client.post(f"{BASE}/imports/preview")
    assert preview.status_code == 200
    batch = ImportBatch.model_validate(preview.json())
    async with database.sessions.begin() as session:
        before = await load_workspace(session)
        await org_fixture.revoke_member(session, "local-developer")
    # When: the same authenticated user approves the staged batch.
    response = await client.post(
        f"{BASE}/imports/{batch.id}/approve",
        json=decision(batch).model_dump(mode="json"),
    )
    # Then: current authorization denies approval and the workspace stays unchanged.
    assert response.status_code == 403
    assert response.json() == {"detail": "Ask a system admin to assign you to a Team."}
    async with database.sessions() as session:
        assert await load_workspace(session) == before
        stored = await session.get(ImportBatchRow, batch.id)
        assert stored is not None
        assert ImportBatch.model_validate_json(stored.payload_json) == batch


@pytest.mark.usefixtures("jade")
async def test_approval_conflicts_without_workspace_writes_when_staged_payload_is_tampered(
    client: httpx.AsyncClient,
    settings: Settings,
    database: Database,
) -> None:
    # Given: bytes altered after preview under the original content-addressed filename.
    preview = await client.post(f"{BASE}/imports/preview")
    assert preview.status_code == 200
    batch = ImportBatch.model_validate(preview.json())
    async with database.sessions() as session:
        before = await load_workspace(session)
    staged = settings.data_dir / "evidence" / batch.source_sha256
    staged.write_bytes(staged.read_bytes() + b"\n-- altered after preview\n")
    # When: approval presents the original reviewed hash and version.
    response = await client.post(
        f"{BASE}/imports/{batch.id}/approve",
        json=decision(batch).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    # Then: checksum rejection preserves the workspace and the pending batch.
    assert response.status_code == 409
    assert response.json() == {"detail": "Staged source checksum mismatch"}
    async with database.sessions() as session:
        assert await load_workspace(session) == before
        assert await session.scalar(select(ExternalIdentityRow.source_id)) is None
        stored = await session.get(ImportBatchRow, batch.id)
        assert stored is not None
        assert ImportBatch.model_validate_json(stored.payload_json) == batch
        assert stored.applied_version is None


async def test_replacement_is_blocked_with_exact_field_diff_when_source_changes(
    database: Database,
    approved: ImportBatch,
) -> None:
    # Given: an approved dataset and one changed Person.name in valid source SQL.
    source = bundled_snapshot()
    person = next(row for row in source.rows if row.table == "Person")
    assert person.values["name"] == "Tan Wei Ming"
    changed = parse_snapshot(
        source.raw_sql.replace("'Tan Wei Ming'", "'Tan Wei Ming Revised'", 1).encode(),
    )
    assert changed.sha256 != approved.source_sha256
    async with database.sessions.begin() as session:
        before = await load_workspace(session, locked=True)
        # When: staging the changed export after approval.
        batch = await stage_import(session, before, changed, org_fixture.ACTOR)
    # Then: the exact field diff is durable while the approved dataset stays intact.
    assert batch.status == "blocked"
    assert batch.id != approved.id
    assert batch.source_sha256 == changed.sha256
    assert batch.changes == [
        f'Changed Person/{person.values["id"]}.name: "Tan Wei Ming" → "Tan Wei Ming Revised"',
    ]
    async with database.sessions() as session:
        assert await load_workspace(session) == before
        original = await session.get(ImportBatchRow, approved.id)
        blocked = await session.get(ImportBatchRow, batch.id)
        assert original is not None and blocked is not None
        assert ImportBatch.model_validate_json(original.payload_json) == approved
        assert ImportBatch.model_validate_json(blocked.payload_json) == batch


async def test_rollback_conflicts_when_imported_object_has_a_saved_graph_view(
    client: httpx.AsyncClient,
    approved: ImportBatch,
) -> None:
    # Given: a saved presentation view referencing an imported object.
    before = Workspace.model_validate((await client.get(f"{BASE}/workspace")).json())
    url = f"{BASE}/graph/views/{uuid4()}"
    candidate = SaveGraphView(
        name="Imported object review",
        expected_version=0,
        state=GraphViewState(
            nodes=[
                GraphNodePosition(
                    id=graph_entities(before.ontology)[0].id, x=20, y=40, pinned=True
                ),
            ]
        ),
    )
    saved = await client.put(url, json=candidate.model_dump(mode="json"))
    assert saved.status_code == 200
    view = GraphView.model_validate(saved.json())
    # When: the reviewer requests rollback with the approved batch decision.
    response = await client.post(
        f"{BASE}/imports/{approved.id}/rollback",
        json=decision(approved).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    # Then: rollback is blocked and both evidence and saved presentation are preserved.
    assert response.status_code == 409
    assert response.json() == {
        "detail": "Workspace has saved views, conversations or jobs; reconcile before rollback"
    }
    assert Workspace.model_validate((await client.get(f"{BASE}/workspace")).json()) == before
    assert GraphView.model_validate((await client.get(url)).json()) == view
