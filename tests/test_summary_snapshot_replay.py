from dataclasses import replace
from typing import Final

import httpx
import org_fixture
import pytest
from fastapi import HTTPException
from pipeline_support import pipeline_people, pipeline_preview, publish_pipeline
from test_dataset_support import approve, create_people, finish_preview, upload_csv, workspace
from test_property_api import selection_request
from test_summary_snapshot_support import joined_revision, snapshot

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import DatasetIdentity
from harbor.dataset_rows import DatasetIdentityRow
from harbor.schemas import Proposal

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]


async def test_ordinary_snapshot_replays_approved_upload(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await create_people(client)
    revision = await approve(client, await finish_preview(client, settings, fixture))
    result = await snapshot(settings, revision)
    assert [(row.source_id, row.properties) for row in result.records] == [
        ("001", {"country": "GB"}),
        ("002", {"country": "US"}),
    ]
    assert result.manifest.source_sha256 == fixture.upload.source_sha256
    assert result.manifest.revision_id == revision.id
    assert result.lineage[0].source.quote == "001,Ada,GB\n"
    assert result == await snapshot(settings, revision)


async def test_transformed_snapshot_keeps_raw_and_derived_values(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await pipeline_people(client)
    revision = await publish_pipeline(client, await pipeline_preview(client, settings, fixture))
    result = await snapshot(settings, revision)
    assert [row.properties["country"] for row in result.records] == ["GB", "US"]
    assert result.lineage[0].raw_values["country"] == " gb "
    assert result.lineage[0].source.quote == "001, Ada , gb \n"
    assert result.lineage[0].property_fields["country"] == "country_code"
    assert result.lineage[0].pipeline == fixture.pipeline
    assert result.manifest.output_sha256 == revision.output_sha256


async def test_joined_snapshot_is_accepted_while_join_reference_still_refuses_it(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    revision, reference = await joined_revision(client, settings)
    refused = await client.get(
        f"/api/join-references/{revision.dataset_id}/{revision.id}",
    )
    assert refused.status_code == 422, refused.text
    result = await snapshot(settings, revision)
    assert [row.source_id for row in result.records] == ["a1", "a2"]
    assert result.records[0].properties["country"] == "GB"
    assert result.manifest.reference_manifest == revision.reference_manifest
    assert result.lineage[0].reference_source is not None
    assert result.lineage[0].reference_source.revision_id == reference.id
    assert result.lineage[0].reference_pipeline is not None
    assert result.lineage[0].reference_pipeline.engine_version == "1"
    assert result.lineage[1].reference_source is None


async def test_unapproved_snapshot_is_rejected(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    revision = await finish_preview(client, settings, await create_people(client))
    assert revision.status == "ready"
    with pytest.raises(HTTPException) as rejected:
        await snapshot(settings, revision)
    assert rejected.value.status_code == 422


async def test_current_identity_payload_does_not_supply_historical_snapshot(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await create_people(client)
    revision = await approve(client, await finish_preview(client, settings, fixture))
    original = await snapshot(settings, revision)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(DatasetIdentityRow, (revision.dataset_id, "001"))
            assert row is not None
            identity = DatasetIdentity.model_validate_json(row.payload_json)
            altered = identity.record.model_copy(update={"properties": {"country": "CURRENT"}})
            row.payload_json = identity.model_copy(update={"record": altered}).model_dump_json()
    finally:
        await database.close()
    assert await snapshot(settings, revision) == original


async def test_display_selection_does_not_override_latest_or_historical_snapshot(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await create_people(client, b"id,name,country\n001,Ada,GB\n")
    first = await approve(client, await finish_preview(client, settings, fixture))
    request = await selection_request(client)
    response = await client.post("/api/proposals", json=request.model_dump(mode="json"))
    assert response.status_code == 200, response.text
    proposal = Proposal.model_validate(response.json())
    response = await client.post(
        f"/api/proposals/{proposal.id}/review",
        json={"decision": "approved"},
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    upload = await upload_csv(client, fixture.dataset, b"id,name,country\n001,Ada,TW\n")
    latest = await approve(
        client, await finish_preview(client, settings, replace(fixture, upload=upload))
    )
    current = await workspace(client)
    assert current.ontology is not None
    assert current.ontology.objects[0].properties["country"] == "GB"
    assert (await snapshot(settings, latest)).records[0].properties["country"] == "TW"
    assert (await snapshot(settings, first)).records[0].properties["country"] == "GB"


async def test_omitted_rows_are_excluded_from_latest_snapshot_without_removing_old_objects(
    client: httpx.AsyncClient,
    settings: Settings,
) -> None:
    fixture = await create_people(client)
    first = await approve(client, await finish_preview(client, settings, fixture))
    before = await workspace(client)
    upload = await upload_csv(client, fixture.dataset, b"id,name,country\n001,Ada,GB\n")
    latest = await approve(
        client, await finish_preview(client, settings, replace(fixture, upload=upload))
    )
    current = await workspace(client)
    assert before.ontology is not None and current.ontology is not None
    assert current.ontology.objects == before.ontology.objects
    assert len(current.ontology.objects) == 2
    assert [r.source_id for r in (await snapshot(settings, latest)).records] == ["001"]
    assert [r.source_id for r in (await snapshot(settings, first)).records] == ["001", "002"]
