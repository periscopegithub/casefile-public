from collections.abc import Callable
from uuid import uuid4

import httpx
import org_fixture
import pytest
from e10_support import activate_policy, quality_decision
from test_dataset_support import PREFIX, create_people, finish_preview, role, workspace

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import DatasetRevision, PreviewResult
from harbor.dataset_rows import DatasetRevisionRow
from harbor.org_rules import HIGHER_TEAM_ONLY, NO_TEAM, SAME_PERSON

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]


async def test_policy_override_is_rejected_and_duplicate_preview_does_not_change_pin(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client)
    version = await activate_policy(client, fixture.dataset, "blocking")
    request = {
        "upload_id": fixture.upload.id,
        "mapping_version": fixture.mapping.version,
        "expected_version": (await workspace(client)).meta.version,
        "request_id": str(uuid4()),
    }
    path = f"{PREFIX}/{fixture.dataset.id}/previews"
    response = await client.post(path, json={**request, "quality_policy_version": None})
    assert response.status_code == 422
    original = await client.post(path, json=request)
    assert original.status_code == 202, original.text
    assert original.json()["quality_policy_version"] == version
    assert (await client.post(path, json=request)).json() == original.json()
    changed = await client.post(path, json={**request, "expected_version": 999})
    assert changed.status_code == 409


async def test_approval_rechecks_eligibility(client: httpx.AsyncClient, settings: Settings) -> None:
    # Given a ready quality-checked preview drafted by local-developer.
    fixture = await create_people(client)
    await activate_policy(client, fixture.dataset, "blocking")
    revision = await finish_preview(client, settings, fixture)
    payload = quality_decision(revision).model_dump(mode="json")
    path = f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}"
    # When the drafter, then a second person in a read-only Team, approve it.
    own = await client.post(path + "/approve", json=payload)
    await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
    read_only = await client.post(
        path + "/approve", json=payload, headers=org_fixture.APPROVER_HEADERS
    )
    # Then both are refused with the D9 reason.
    assert (own.status_code, own.json()) == (403, {"detail": SAME_PERSON})
    assert (read_only.status_code, read_only.json()) == (403, {"detail": HIGHER_TEAM_ONLY})
    # And once the drafter loses its Team, it can't read the revision or the policies.
    await role(settings, "viewer")
    for url in (path, f"{PREFIX}/{revision.dataset_id}/quality-policies"):
        response = await client.get(url)
        assert (response.status_code, response.json()) == (403, {"detail": NO_TEAM})


async def test_persisted_report_tamper_cannot_turn_failed_check_into_pass(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    fixture = await create_people(client, b"id,name,country\n001,Ada,\n")
    await activate_policy(client, fixture.dataset, "blocking")
    revision = await finish_preview(client, settings, fixture)
    assert revision.quality_report
    forged_report = revision.quality_report.model_copy(update={"results": ()})
    forged = revision.model_copy(update={"status": "ready", "quality_report": forged_report})
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(DatasetRevisionRow, revision.id)
            assert row
            preview = PreviewResult.model_validate_json(row.preview_json)
            row.payload_json = forged.model_dump_json()
            row.preview_json = preview.model_copy(
                update={"quality_report": forged_report}
            ).model_dump_json()
    finally:
        await database.close()
    path = f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}/approve"
    response = await client.post(
        path,
        json=quality_decision(forged).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409, response.text
    assert not (await workspace(client)).evidence


@pytest.mark.usefixtures("org")
async def test_published_reports_follow_the_upload_source_and_policies_stay_definitions(
    client: httpx.AsyncClient,
    settings: Settings,
    client_as: Callable[[str], httpx.AsyncClient],
) -> None:
    # Given a published quality-checked revision of a T0001 upload, then a newer draft run.
    fixture = await create_people(client)
    await activate_policy(client, fixture.dataset, "blocking")
    revision = await finish_preview(client, settings, fixture)
    path = f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}"
    response = await client.post(
        path + "/approve",
        json=quality_decision(revision).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    warning = await activate_policy(client, fixture.dataset, "warning")
    draft = await finish_preview(client, settings, fixture)
    policies = f"{PREFIX}/{revision.dataset_id}/quality-policies"
    cara, vic = client_as("cara"), client_as("vic")

    # When cara (T0001 reads the upload's source) reads the report and the operations.
    published = DatasetRevision.model_validate((await cara.get(path)).json())
    response = await cara.get("/api/operations")
    assert response.status_code == 200, response.text
    summary = response.json()[0]

    # Then she reads the published report and the latest run.
    assert published.quality_report == revision.quality_report
    assert summary["latest_published"]["id"] == revision.id
    assert summary["latest_run"]["id"] == draft.id
    assert summary["active_quality_version"] == warning

    # And vic (T0004, no T0001) sees the dataset with no revision or upload id.
    response = await vic.get("/api/operations")
    assert response.status_code == 200, response.text
    hidden = response.json()[0]
    assert hidden["dataset"]["id"] == fixture.dataset.id
    assert hidden["latest_published"] is None and hidden["latest_run"] is None
    for value in (revision.id, draft.id, fixture.upload.id):
        assert value not in response.text

    # And the quality policy definitions list the same for both.
    listed = [(await reader.get(policies)) for reader in (cara, vic)]
    assert [item.status_code for item in listed] == [200, 200], listed[1].text
    assert listed[0].json() == listed[1].json()
    assert {item["version"] for item in listed[0].json()} == {1, warning}
