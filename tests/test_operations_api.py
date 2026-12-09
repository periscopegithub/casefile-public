import httpx
import org_fixture
import pytest
from join_api_support import join_decision, join_fixture
from object_set_seed import user_client
from pipeline_support import pipeline_preview
from test_dataset_support import (
    PREFIX,
    DatasetFixture,
    approve,
    create_people,
    finish_preview,
    upload_csv,
)

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]
OPERATIONS = "/api/operations"


async def test_operations_has_explicit_empty_state(client: httpx.AsyncClient) -> None:
    # Given an empty synthetic workspace; when operations are inspected.
    response = await client.get(OPERATIONS)
    # Then no data is fabricated.
    assert response.status_code == 200, response.text
    assert response.json() == []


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


async def test_operations_hide_revisions_the_reader_cannot_read(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a dataset whose upload carries the root source, one approved and one pending revision.
    fixture = await create_people(client)
    approved = await approve(client, await finish_preview(client, settings, fixture))
    upload = await upload_csv(client, fixture.dataset, b"id,name,country\n001,Ada,DE\n")
    pending = await finish_preview(
        client, settings, DatasetFixture(fixture.dataset, fixture.mapping, upload)
    )
    await outsider(settings, "vic")
    async with user_client(settings, "vic") as vic:
        # When vic, whose Team does not read the root source, opens operations.
        response = await vic.get(OPERATIONS)
    # Then she sees the dataset definition and no revision or upload of it.
    assert response.status_code == 200, response.text
    [listed] = response.json()
    assert listed["dataset"]["id"] == fixture.dataset.id
    assert (listed["latest_published"], listed["latest_run"]) == (None, None)
    assert (listed["upstream"], listed["downstream"]) == (None, [])
    for hidden in (approved.id, pending.id, fixture.upload.id, upload.id):
        assert hidden not in response.text
    # And a reader of the root source sees both revisions.
    [seen] = (await client.get(OPERATIONS)).json()
    assert (seen["latest_published"]["id"], seen["latest_run"]["id"]) == (approved.id, pending.id)


async def test_operations_newer_reference_is_advisory_and_does_not_rebind(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a published reference and a published consumer pinned to it.
    reference = await create_people(client)
    original = await approve(client, await finish_preview(client, settings, reference))
    consumer = await join_fixture(client, original)
    preview = await pipeline_preview(client, settings, consumer)
    published = await client.post(
        f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve",
        json=join_decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert published.status_code == 200, published.text
    upload = await upload_csv(client, reference.dataset, b"id,name,country\n001,Ada,DE\n")
    revised = await approve(
        client,
        await finish_preview(
            client, settings, DatasetFixture(reference.dataset, reference.mapping, upload)
        ),
    )
    # When operations is read after the newer reference is approved.
    response = await client.get(OPERATIONS)
    assert response.status_code == 200, response.text
    values = response.json()
    target = next(v for v in values if v["dataset"]["id"] == preview.dataset_id)
    source = next(v for v in values if v["dataset"]["id"] == reference.dataset.id)
    # Then dependency history remains pinned and the newer version is only advisory.
    assert target["latest_published"]["id"] == preview.id
    assert target["upstream"]["revision_id"] == original.id
    assert target["upstream"]["latest_revision_id"] == revised.id
    assert target["upstream"]["newer_available"] is True
    assert source["downstream"][0]["revision_id"] == preview.id
