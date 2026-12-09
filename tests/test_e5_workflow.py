from typing import Literal

import httpx
import org_fixture
import pytest
from test_e5_support import (
    PendingReview,
    assert_no_model_usage,
    set_role,
    workspace_at,
)

from harbor.config import Settings
from harbor.import_contracts import ImportBatch, ImportDecision
from harbor.org_rules import HIGHER_TEAM_ONLY, NO_TEAM, SAME_PERSON, TEAM_CANNOT_APPROVE
from harbor.schemas import Proposal

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_e5_support"]


async def test_source_backed_proposal_requires_another_approver_and_approval_is_idempotent(
    client: httpx.AsyncClient,
    settings: Settings,
    e5_pending: PendingReview,
) -> None:
    # Given an imported Jade workspace and a worker-completed noAI conversation with a pending
    # proposal.
    proposal = e5_pending.proposal
    url = f"/api/proposals/{proposal.id}/review"
    before = await workspace_at(client)
    assert before.tasks == []
    assert before.runs == []
    denied = await client.post(url, json={"decision": "approved"})
    assert denied.status_code == 403
    assert denied.json() == {"detail": SAME_PERSON}
    assert await workspace_at(client) == before
    # When the approver approves and repeats the same decision.
    approver = org_fixture.APPROVER_HEADERS
    response = await client.post(url, json={"decision": "approved"}, headers=approver)
    assert response.status_code == 200
    assert Proposal.model_validate_json(response.content).status == "approved"
    after = await workspace_at(client)
    repeated = await client.post(url, json={"decision": "approved"}, headers=approver)
    assert repeated.status_code == 200
    # Then exactly one task exists, retaining evidence and one approval audit event.
    assert await workspace_at(client) == after
    assert len(after.tasks) == 1 and after.tasks[0].id == proposal.id
    assert after.proposals[0].evidence_ids == proposal.evidence_ids
    assert sum(a.operation == "action.approved" for a in after.audit) == 1
    rejected = await client.post(url, json={"decision": "rejected"}, headers=approver)
    assert rejected.status_code == 409
    await assert_no_model_usage(settings)


async def test_duplicate_and_conflicting_proposals_and_independent_approvals(
    client: httpx.AsyncClient,
    settings: Settings,
    e5_pending: PendingReview,
) -> None:
    # Given a source-backed pending proposal.
    base = "/api/proposals"
    payload = e5_pending.request.model_dump()
    before = await workspace_at(client)
    # When clients retry, reuse keys with different content, and approve a second proposal.
    duplicate = await client.post(base, json=payload)
    assert duplicate.status_code == 200
    assert Proposal.model_validate_json(duplicate.content) == e5_pending.proposal
    assert await workspace_at(client) == before
    assert (
        await client.post(base, json={**payload, "title": "Changed request"})
    ).status_code == 409
    second = await client.post(base, json={**payload, "idempotency_key": "e5-competing"})
    assert second.status_code == 200
    competing = Proposal.model_validate_json(second.content)
    approver = org_fixture.APPROVER_HEADERS
    assert (
        await client.post(
            f"{base}/{competing.id}/review", json={"decision": "approved"}, headers=approver
        )
    ).status_code == 200
    first = await client.post(
        f"{base}/{e5_pending.proposal.id}/review", json={"decision": "approved"}, headers=approver
    )
    # Then approving one task proposal does not make the other stale.
    assert first.status_code == 200
    late = await client.post(base, json={**payload, "idempotency_key": "e5-older-version"})
    assert late.status_code == 200
    assert Proposal.model_validate_json(late.content).expected_version == before.meta.version + 2
    future = {**payload, "idempotency_key": "e5-future", "expected_version": 999}
    assert (await client.post(base, json=future)).status_code == 409
    after = await workspace_at(client)
    assert len(after.tasks) == 2
    assert after.meta.version == before.meta.version + 2


@pytest.mark.parametrize("member", ["no_team", "investigator"])
async def test_import_and_review_authorization(
    client: httpx.AsyncClient,
    settings: Settings,
    e5_pending: PendingReview,
    member: Literal["no_team", "investigator"],
) -> None:
    # Given an investigator (a read-only Team) with a staged import batch, her own pending
    # proposal and a pending proposal by the approver.
    base = "/api"
    batch = ImportBatch.model_validate((await client.get(f"{base}/imports")).json()[0])
    decision = ImportDecision(
        source_sha256=batch.source_sha256,
        expected_version=batch.expected_version,
        acknowledged=True,
    )
    other = await client.post(
        f"{base}/proposals",
        json={**e5_pending.request.model_dump(), "idempotency_key": "e5-approver-proposal"},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert other.status_code == 200, other.text
    others = Proposal.model_validate_json(other.content)
    before = await workspace_at(client)
    if member == "no_team":
        await org_fixture.revoke(settings, "local-developer")
    # When the member attempts import and proposal decisions.
    responses = {
        "preview": await client.post(f"{base}/imports/preview"),
        **{
            action: await client.post(
                f"{base}/imports/{batch.id}/{action}", json=decision.model_dump()
            )
            for action in ("approve", "rollback")
        },
        "own review": await client.post(
            f"{base}/proposals/{e5_pending.proposal.id}/review", json={"decision": "approved"}
        ),
        "other review": await client.post(
            f"{base}/proposals/{others.id}/review", json={"decision": "approved"}
        ),
    }
    # Then each is refused with the sentence for that member.
    if member == "investigator":
        expected = {
            "preview": TEAM_CANNOT_APPROVE,
            "approve": HIGHER_TEAM_ONLY,
            "rollback": HIGHER_TEAM_ONLY,
            "own review": SAME_PERSON,
            "other review": HIGHER_TEAM_ONLY,
        }
    else:
        conversation = e5_pending.detail.conversation
        responses |= {
            "imports": await client.get(f"{base}/imports"),
            "conversation": await client.post(f"{base}/conversations", json={}),
            "proposal": await client.post(
                f"{base}/proposals", json=e5_pending.request.model_dump()
            ),
            "turn": await client.post(
                f"{base}/conversations/{conversation.id}/turns",
                json={
                    "question": "Show evidence",
                    "mode": "evidence_search",
                    "request_id": "00000000-0000-4000-8000-000000000001",
                },
            ),
        }
        expected = dict.fromkeys(responses, NO_TEAM)
    assert {name: (r.status_code, r.json()) for name, r in responses.items()} == {
        name: (403, {"detail": detail}) for name, detail in expected.items()
    }
    # And denied requests leave the workspace and pending proposals untouched.
    await set_role(settings, "investigator")
    assert await workspace_at(client) == before
