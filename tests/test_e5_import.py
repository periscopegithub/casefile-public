import httpx
import org_fixture
import pytest
from sqlalchemy import text
from test_e5_support import workspace_at

from harbor.config import Settings
from harbor.database import Database
from harbor.import_contracts import ImportBatch, ImportDecision
from harbor.schemas import graph_entities, graph_links
from harbor.store import load_workspace, save_workspace

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_e5_support"]


async def test_preview_is_nonapplying_and_approved_import_is_idempotent(
    client: httpx.AsyncClient,
    jade: None,
) -> None:
    # Given an empty workspace.
    before = await workspace_at(client)
    assert before.evidence == [] and graph_entities(before.ontology) == []
    # When preview is requested, then the workspace is not changed.
    preview = await client.post("/api/imports/preview")
    assert preview.status_code == 200
    batch = ImportBatch.model_validate_json(preview.content)
    assert batch.status == "ready" and batch.errors == []
    assert batch.counts["objects"] == 165 and batch.counts["text_artifacts"] == 25
    assert await workspace_at(client) == before
    decision = ImportDecision(
        expected_version=batch.expected_version,
        source_sha256=batch.source_sha256,
        acknowledged=True,
    )
    endpoint = f"/api/imports/{batch.id}/approve"
    response = await client.post(
        endpoint, json=decision.model_dump(), headers=org_fixture.APPROVER_HEADERS
    )
    assert response.status_code == 200
    applied = await workspace_at(client)
    assert len(graph_entities(applied.ontology)) == 165
    assert len(graph_links(applied.ontology)) == 200
    assert applied.proposals == [] and applied.tasks == []
    assert (
        await client.post(
            endpoint, json=decision.model_dump(), headers=org_fixture.APPROVER_HEADERS
        )
    ).status_code == 200
    assert await workspace_at(client) == applied
    assert sum(a.operation == "import.approve" for a in applied.audit) == 1


async def test_forged_and_stale_import_approvals_cannot_apply_records(
    client: httpx.AsyncClient,
    settings: Settings,
    jade: None,
) -> None:
    # Given a ready preview and a newer workspace version persisted by another writer.
    response = await client.post("/api/imports/preview")
    assert response.status_code == 200
    batch = ImportBatch.model_validate_json(response.content)
    endpoint = f"/api/imports/{batch.id}/approve"
    decision = ImportDecision(
        expected_version=batch.expected_version,
        source_sha256=batch.source_sha256,
        acknowledged=True,
    )
    forged = decision.model_copy(update={"source_sha256": "0" * 64})
    assert (
        await client.post(endpoint, json=forged.model_dump(), headers=org_fixture.APPROVER_HEADERS)
    ).status_code == 409
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            assert await session.scalar(text("SELECT current_schema()")) == settings.database_schema
            workspace = await load_workspace(session, locked=True)
            await save_workspace(
                session,
                workspace.model_copy(
                    update={
                        "meta": workspace.meta.model_copy(
                            update={"version": workspace.meta.version + 1}
                        ),
                    }
                ),
            )
    finally:
        await database.close()
    before = await workspace_at(client)
    # When approval uses the stale preview version.
    response = await client.post(
        endpoint, json=decision.model_dump(), headers=org_fixture.APPROVER_HEADERS
    )
    # Then neither records nor an approval audit entry are applied.
    assert response.status_code == 409
    assert await workspace_at(client) == before
    assert before.evidence == [] and before.tasks == []
    assert not any(a.operation == "import.approve" for a in before.audit)
