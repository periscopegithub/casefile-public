from hashlib import sha256

import httpx
import org_fixture
import pytest
from test_chat_backup import read_backup
from test_e5_support import (
    assert_no_model_usage,
    assert_sources,
    detail_at,
    pending_review,
    queue_turn,
    restarted_client,
    workspace_at,
)

from harbor.config import Settings
from harbor.import_contracts import ImportBatch
from harbor.maintenance import export_backup, import_backup
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_e5_support", "test_chat_backup"]


async def test_workspace_restores_citations_pending_and_approved_proposals_and_audit(
    client: httpx.AsyncClient,
    settings: Settings,
    restore_settings: Settings,
    e5_ready: ImportBatch,
) -> None:
    # Given two source-backed conversations in the workspace, one approved proposal and one
    # pending.
    reviews = []
    for _ in range(2):
        conversation = await queue_turn(client)
        await run_worker(settings, once=True)
        reviews.append(await pending_review(client, conversation))
    response = await client.post(
        f"/api/proposals/{reviews[0].proposal.id}/review",
        json={"decision": "approved"},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    original = await workspace_at(client)
    assert {p.id: p.status for p in original.proposals} == {
        reviews[0].proposal.id: "approved",
        reviews[1].proposal.id: "pending",
    }
    assert [t.id for t in original.tasks] == [reviews[0].proposal.id]
    source_url = f"/api/imports/{e5_ready.id}/source"
    original_source = await client.get(source_url)
    assert original_source.status_code == 200
    assert sha256(original_source.content).hexdigest() == e5_ready.source_sha256
    backup_path = settings.data_dir / "e5-workspace.json"
    # When the full backup is restored to a second isolated UUID schema and separate directory.
    await export_backup(settings, backup_path)
    snapshot = read_backup(backup_path)
    assert [w.meta for w in snapshot.workspaces] == [original.meta]
    assert settings.database_schema != restore_settings.database_schema
    await import_backup(restore_settings, backup_path)
    async with restarted_client(restore_settings) as restored:
        # Then exact records, proposals, tasks, audits and downloadable source bytes survive.
        workspace = await workspace_at(restored)
        assert workspace == original
        assert workspace.audit and workspace.proposals
        for evidence in workspace.evidence:
            payload = (restore_settings.data_dir / "evidence" / evidence.file_sha256).read_bytes()
            assert sha256(payload).hexdigest() == evidence.file_sha256
        for review in reviews:
            detail = await detail_at(restored, review.detail.conversation)
            assert detail == review.detail
            assert_sources(detail, original)
        imported = await restored.get(source_url)
        assert imported.status_code == 200 and imported.content == original_source.content
        batch = (await restored.get("/api/imports")).json()[0]
        assert ImportBatch.model_validate(batch) == e5_ready
    reexport_path = settings.data_dir / "e5-restored.json"
    await export_backup(restore_settings, reexport_path)
    reexport = read_backup(reexport_path)
    assert reexport.files == snapshot.files
    assert reexport.imports == snapshot.imports
    assert sorted(reexport.external_identities, key=lambda item: item.object_id) == sorted(
        snapshot.external_identities,
        key=lambda item: item.object_id,
    )
    assert sorted(reexport.jobs, key=lambda item: item.id) == sorted(
        snapshot.jobs, key=lambda item: item.id
    )
    assert sorted(reexport.chat_turns, key=lambda item: item.id) == sorted(
        snapshot.chat_turns, key=lambda item: item.id
    )
    assert sorted(reexport.conversations, key=lambda item: item.id) == sorted(
        snapshot.conversations, key=lambda item: item.id
    )
    assert reexport.model_usage == {}
    await assert_no_model_usage(settings)
    await assert_no_model_usage(restore_settings)
