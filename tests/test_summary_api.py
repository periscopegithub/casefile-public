from typing import Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from sqlalchemy import func, select
from test_dataset_support import workspace
from test_summary_api_support import (
    SUMMARIES,
    publish_summary,
    queue_summary,
    ready_summary,
    review_summary,
    summary_fixture,
)

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.summary_rows import SummaryRunRow
from harbor.summary_run_contracts import PreviewSummary, SummaryRun

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]


async def test_summary_publishes_without_ontology_mutation(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    before = await workspace(client)
    value = await ready_summary(client, settings, fixture)
    assert value.result and value.result.input_rows == 2
    assert [group.measures[0].value for group in value.result.groups] == [1, 1]
    assert len(value.source_rows) == 2
    assert value.source_rows[0].source.quote == "001,Ada,GB\n"
    assert value.input_manifest and value.input_manifest.revision_id == fixture.revision.id
    result = await publish_summary(client, value)
    after = await workspace(client)
    assert result.status == "published" and result.applied_version == before.meta.version + 1
    assert after.meta.version == before.meta.version + 1
    assert after.model_dump(exclude={"meta", "audit"}) == before.model_dump(
        exclude={"meta", "audit"}
    )
    response = await client.get(
        f"{SUMMARIES}/{value.summary_id}/runs/{value.id}/groups/0/contributions"
    )
    assert response.status_code == 200 and len(response.json()) == 1
    assert response.json()[0]["source_id"] == value.result.groups[0].source_ids[0]


async def test_summary_preview_is_persistent_and_idempotent(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    value = await queue_summary(client, fixture)
    assert value.status == "queued" and value.result is None
    payload = value.model_dump(mode="json", include=set(PreviewSummary.model_fields))
    endpoint = f"{SUMMARIES}/{fixture.summary.id}/runs"
    repeated = await client.post(endpoint, json=payload)
    assert repeated.status_code == 202 and repeated.json()["id"] == value.id
    changed = await client.post(endpoint, json={**payload, "expected_version": 999})
    assert changed.status_code == 409
    database = Database(settings)
    try:
        async with database.sessions() as session:
            jobs = list(
                await session.scalars(select(JobRow).where(JobRow.kind == "summary_preview"))
            )
            assert len(jobs) == 1 and jobs[0].id == value.job_id
    finally:
        await database.close()


async def test_summary_publications_deduplicate_identical_runs(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await summary_fixture(client, settings)
    first = await ready_summary(client, settings, fixture)
    second = await ready_summary(client, settings, fixture)
    published = await publish_summary(client, first)
    duplicate = await publish_summary(client, second)
    assert duplicate.publication_id == published.id
    assert duplicate.applied_version == published.applied_version
    current = await workspace(client)
    assert current.meta.version == published.applied_version
    assert len([a for a in current.audit if a.operation == "summary.published"]) == 1
    database = Database(settings)
    try:
        async with database.sessions() as session:
            count = await session.scalar(
                select(func.count())
                .select_from(SummaryRunRow)
                .where(SummaryRunRow.publication_sha256.is_not(None))
            )
            assert count == 1
    finally:
        await database.close()


async def test_summary_review_retry_is_exact(client: httpx.AsyncClient, settings: Settings) -> None:
    value = await ready_summary(client, settings, await summary_fixture(client, settings))
    request = review_summary(value).model_dump(mode="json")
    endpoint = f"{SUMMARIES}/{value.summary_id}/runs/{value.id}"
    first = await client.post(
        endpoint + "/approve", json=request, headers=org_fixture.APPROVER_HEADERS
    )
    repeated = await client.post(
        endpoint + "/approve", json=request, headers=org_fixture.APPROVER_HEADERS
    )
    assert first.status_code == repeated.status_code == 200
    assert first.json() == repeated.json()
    assert (
        await client.post(endpoint + "/reject", json=request, headers=org_fixture.APPROVER_HEADERS)
    ).status_code == 409


async def outsider(settings: Settings, staff_id: str) -> None:
    """A user whose read-only Team reads only its own source, not the root's (R5)."""
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            root_id = (await org_store.load_tree(session)).root_id
            team = await org_fixture.add_team(
                session, root_id, "Financial crime", "Test", "Test", "read", readers=()
            )
            await org_store.create_user(
                session, org_fixture.ACTOR, staff_id=staff_id, display_name="Vic", team_id=team.id
            )
    finally:
        await database.close()


async def test_summary_definitions_list_for_every_user_and_runs_follow_their_inputs(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a summary with two definition versions, a published run and a pending run, both over
    # an upload that carries the root source.
    fixture = await summary_fixture(client, settings)
    value = await publish_summary(client, await ready_summary(client, settings, fixture))
    version = fixture.definition.model_dump(
        mode="json", include={"dataset_id", "group_by", "measures"}
    )
    response = await client.post(
        f"{SUMMARIES}/{fixture.summary.id}/versions",
        json={**version, "request_id": str(uuid4())},
    )
    assert response.status_code == 201 and response.json()["version"] == 2
    pending = await queue_summary(client, fixture)
    await outsider(settings, "vic")
    base = f"{SUMMARIES}/{fixture.summary.id}"
    async with user_client(settings, "vic") as vic:
        # When vic, whose Team does not read the root source, reads the summary.
        listed = await vic.get(SUMMARIES)
        detail = await vic.get(base)
        versions = await vic.get(f"{base}/versions")
        second = await vic.get(f"{base}/versions/2")
        runs = await vic.get(f"{base}/runs")
        hidden = [(await vic.get(f"{base}/runs/{run_id}")) for run_id in (value.id, pending.id)]
        unknown = await vic.get(f"{base}/runs/{uuid4()}")
    # Then the summary and every definition version list for her (definitions, D11).
    assert listed.status_code == 200, listed.text
    assert [s["id"] for s in listed.json()] == [fixture.summary.id]
    assert detail.status_code == 200, detail.text
    assert [v["version"] for v in versions.json()] == [2, 1]
    assert second.status_code == 200 and second.json()["version"] == 2
    # And no run over the root's upload lists, and each looks like an unknown id.
    assert runs.status_code == 200 and runs.json() == []
    for response in hidden:
        assert (response.status_code, response.text) == (unknown.status_code, unknown.text)
    assert unknown.status_code == 404
    # And a reader of the root source sees both runs.
    seen = (await client.get(f"{base}/runs")).json()
    assert {run["id"] for run in seen} == {value.id, pending.id}
    assert SummaryRun.model_validate(next(r for r in seen if r["id"] == value.id)).source_rows


async def test_run_approval_answers_as_publication_decides(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a ready run local-developer previewed
    value = await ready_summary(client, settings, await summary_fixture(client, settings))
    base = f"{SUMMARIES}/{value.summary_id}/runs"
    path = f"{base}/{value.id}/approval"
    approver = dict(org_fixture.APPROVER_HEADERS)

    # When its author and the helper approver ask whether they may publish it
    own = await client.get(path)
    eligible = await client.get(path, headers=approver)

    # Then the author hears the self rule and the approver may, as its publication agrees
    assert (own.status_code, own.json()) == (
        200,
        {"can_approve": False, "reason": "You proposed this change"},
    )
    assert (eligible.status_code, eligible.json()) == (200, {"can_approve": True, "reason": None})
    assert (await publish_summary(client, value)).status == "published"

    # When an outsider who can't read the inputs, the approver and a read-only member ask
    await outsider(settings, "vic")
    await org_fixture.member(settings, "investigator", "investigator")
    unknown_path = f"{base}/{uuid4()}/approval"
    unknown = await client.get(unknown_path, headers=approver)
    async with user_client(settings, "vic") as vic:
        hidden = await vic.get(path)
        unseen = await vic.get(unknown_path)
    async with user_client(settings, "investigator") as investigator:
        read_only = await investigator.get(unknown_path)

    # Then an unreadable run and an unknown run answer alike, the run being read first
    assert (unknown.status_code, unknown.json()) == (404, {"detail": "Summary run not found"})
    for response in (hidden, unseen, read_only):
        assert (response.status_code, response.text) == (unknown.status_code, unknown.text)

    # And a user without a Team is asked to get one
    await org_fixture.revoke(settings, "local-developer")
    denied = await client.get(path)
    assert (denied.status_code, denied.json()) == (
        403,
        {"detail": "Ask a system admin to assign you to a Team."},
    )
