import httpx
import pytest
from test_dataset_support import approve, create_people, finish_preview, role

from harbor.config import Settings

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]
REFERENCES = "/api/join-references"


async def test_reference_picker_lists_only_approved_exact_revisions(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given
    fixture = await create_people(client)
    revision = await finish_preview(client, settings, fixture)
    # When / Then: unpublished material cannot be picked.
    response = await client.get(REFERENCES)
    assert response.status_code == 200, response.text
    assert response.json() == []
    approved = await approve(client, revision)
    response = await client.get(REFERENCES)
    assert response.status_code == 200, response.text
    summary = response.json()[0]
    assert summary["manifest"]["revision_id"] == approved.id
    assert summary["manifest"]["source_sha256"] == fixture.upload.source_sha256
    assert summary["fields"] == ["$display_name", "country"]
    assert summary["row_count"] == 2
    detail = await client.get(f"{REFERENCES}/{fixture.dataset.id}/{approved.id}")
    assert detail.json() == summary


async def test_reference_picker_denies_viewers(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given
    fixture = await create_people(client)
    revision = await approve(client, await finish_preview(client, settings, fixture))
    path = f"{REFERENCES}/{fixture.dataset.id}/{revision.id}"
    # When / Then
    await role(settings, "viewer")
    assert (await client.get(REFERENCES)).status_code == 403
    assert (await client.get(path)).status_code == 403
