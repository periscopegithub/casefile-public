from collections.abc import Mapping
from typing import Final, Literal, assert_never
from uuid import uuid4

import httpx
import org_fixture
import pytest
from test_dataset_support import (
    PREFIX,
    approve,
    create_people,
    decision,
    finish_preview,
    workspace,
)

from harbor.config import Settings
from harbor.dataset_contracts import DatasetRevision
from harbor.org_rules import HIGHER_TEAM_ONLY, SAME_PERSON

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]
BLOCKED_CSV: Final = b"id,name,country\n001,Ada,GB\n001,Bea,US\n"
APPROVER: Final = org_fixture.APPROVER_HEADERS


async def test_reviewer_can_reject_blocked_revision_without_importing_sources(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    # Given a completed invalid preview with original bytes staged outside evidence.
    fixture = await create_people(client, BLOCKED_CSV)
    preview = await finish_preview(client, settings, fixture)
    assert preview.status == "blocked" and preview.errors
    before = await workspace(client)
    request = decision(preview)
    endpoint = f"{PREFIX}/{fixture.dataset.id}/revisions/{preview.id}"
    # When an approver rejects the exact preview.
    response = await client.post(
        f"{endpoint}/reject", json=request.model_dump(mode="json"), headers=APPROVER
    )
    # Then the decision persists while source bytes, validation errors and records remain.
    assert response.status_code == 200, response.text
    rejected = DatasetRevision.model_validate(response.json())
    assert rejected.status == "rejected" and rejected.errors == preview.errors
    assert rejected.preview_digest == preview.preview_digest
    assert rejected.reviewed_by == org_fixture.APPROVER and rejected.reviewed_at
    assert rejected.decision_request_id == request.request_id and rejected.applied_version is None
    assert DatasetRevision.model_validate((await client.get(endpoint)).json()) == rejected
    after = await workspace(client)
    assert after.model_dump(exclude={"audit"}) == before.model_dump(exclude={"audit"})
    decisions = [event for event in after.audit if event.operation == "dataset.rejected"]
    assert len(decisions) == 1 and decisions[0].target_id == preview.id
    original = await client.get(f"{PREFIX}/{fixture.dataset.id}/uploads/{fixture.upload.id}/source")
    assert original.status_code == 200 and original.content == BLOCKED_CSV


async def test_rejection_retry_is_idempotent_but_cannot_reverse_or_replace_decision(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    # Given an already rejected invalid revision.
    fixture = await create_people(client, BLOCKED_CSV)
    preview = await finish_preview(client, settings, fixture)
    endpoint = f"{PREFIX}/{fixture.dataset.id}/revisions/{preview.id}"
    payload = decision(preview).model_dump(mode="json")
    first = await client.post(f"{endpoint}/reject", json=payload, headers=APPROVER)
    assert first.status_code == 200, first.text
    before = await workspace(client)
    # When the same decision is retried or a conflicting decision is attempted.
    retry = await client.post(f"{endpoint}/reject", json=payload, headers=APPROVER)
    reverse = await client.post(f"{endpoint}/approve", json=payload, headers=APPROVER)
    replace = await client.post(
        f"{endpoint}/reject", json={**payload, "request_id": str(uuid4())}, headers=APPROVER
    )
    # Then only the exact retry succeeds, without any further audit or record writes.
    assert retry.status_code == 200 and retry.json() == first.json()
    assert reverse.status_code == replace.status_code == 409
    assert await workspace(client) == before


async def test_reviewer_can_reject_a_stale_preview_without_applying_its_records(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    # Given a blocked preview made stale by approving a separate valid preview.
    blocked = await create_people(client, BLOCKED_CSV)
    stale = await finish_preview(client, settings, blocked)
    valid = await create_people(client)
    approved = await approve(client, await finish_preview(client, settings, valid))
    before = await workspace(client)
    endpoint = f"{PREFIX}/{blocked.dataset.id}/revisions/{stale.id}"
    # When an approver rejects the exact stale preview.
    response = await client.post(
        f"{endpoint}/reject", json=decision(stale).model_dump(mode="json"), headers=APPROVER
    )
    # Then rejection is recorded without applying the stale preview or changing the version.
    assert response.status_code == 200, response.text
    rejected = DatasetRevision.model_validate(response.json())
    assert rejected.status == "rejected" and rejected.applied_version is None
    assert rejected.errors == stale.errors and rejected.reviewed_by == org_fixture.APPROVER
    assert before.meta.version == approved.applied_version
    after = await workspace(client)
    assert after.meta.version == before.meta.version
    assert after.ontology == before.ontology
    rejected_events = [event for event in after.audit if event.operation == "dataset.rejected"]
    assert rejected_events[-1].target_id == stale.id


@pytest.mark.parametrize(
    "guard",
    [
        "proposer",
        "investigator",
        "source_sha256",
        "preview_digest",
        "mapping_version",
        "expected_version",
        "stale",
        "other_dataset",
        "approve",
    ],
)
async def test_blocked_review_preserves_existing_authority_and_integrity_guards(
    client: httpx.AsyncClient,
    settings: Settings,
    dataset_lab: None,
    guard: Literal[
        "proposer",
        "investigator",
        "source_sha256",
        "preview_digest",
        "mapping_version",
        "expected_version",
        "stale",
        "other_dataset",
        "approve",
    ],
) -> None:
    # Given a blocked preview and one invalid authority, binding or approval condition.
    fixture = await create_people(client, BLOCKED_CSV)
    preview = await finish_preview(client, settings, fixture)
    endpoint = f"{PREFIX}/{fixture.dataset.id}/revisions/{preview.id}/reject"
    payload = decision(preview).model_dump(mode="json")
    headers: Mapping[str, str] | None = APPROVER
    expected_status, detail = 409, None
    match guard:
        case "proposer":
            # The drafter local-developer rejects its own revision.
            headers = None
            expected_status, detail = 403, SAME_PERSON
        case "investigator":
            # A second person in the read-only Investigators Team, a child of the root Team.
            await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
            expected_status, detail = 403, HIGHER_TEAM_ONLY
        case "source_sha256" | "preview_digest":
            payload[guard] = "0" * 64
        case "mapping_version" | "expected_version":
            payload[guard] = 999
        case "stale":
            valid = await create_people(client)
            await approve(client, await finish_preview(client, settings, valid))
            endpoint = endpoint.removesuffix("reject") + "approve"
        case "other_dataset":
            other = await create_people(client)
            endpoint = endpoint.replace(fixture.dataset.id, other.dataset.id)
            expected_status = 404
        case "approve":
            endpoint = endpoint.removesuffix("reject") + "approve"
        case unreachable:
            assert_never(unreachable)
    before = await workspace(client)
    # When the forbidden review is submitted.
    response = await client.post(endpoint, json=payload, headers=headers)
    # Then no decision or records are changed.
    assert response.status_code == expected_status, response.text
    if detail is not None:
        assert response.json() == {"detail": detail}
    assert await workspace(client) == before
