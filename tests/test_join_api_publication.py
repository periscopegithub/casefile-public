from uuid import uuid4

import httpx
import org_fixture
import pytest
from join_api_support import join_decision, join_fixture
from pipeline_support import (
    PIPELINES,
    PipelineFixture,
    pipeline_people,
    pipeline_preview,
    publish_pipeline,
)
from test_dataset_support import (
    PREFIX,
    DatasetFixture,
    approve,
    create_people,
    finish_preview,
    upload_csv,
    workspace,
)

from harbor.config import Settings
from harbor.dataset_contracts import DatasetRevision
from harbor.org_rules import HIGHER_TEAM_ONLY, SAME_PERSON

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]
REFERENCES = "/api/join-references"


async def test_join_publication_binds_reference_and_is_idempotent(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    fixture = await join_fixture(client, reference)
    assert fixture.pipeline.engine_version == "2"
    preview = await pipeline_preview(client, settings, fixture)
    assert preview.status == "ready", preview.errors
    assert preview.reference_manifest and preview.reference_manifest.revision_id == reference.id
    assert preview.pipeline_run and preview.pipeline_run.join
    assert preview.pipeline_run.join.matched_rows == [1]
    assert preview.pipeline_run.join.unmatched_rows == [2]
    path = f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve"
    payload = join_decision(preview).model_dump(mode="json")
    headers = org_fixture.APPROVER_HEADERS
    response = await client.post(
        path, json={**payload, "reference_manifest": None}, headers=headers
    )
    assert response.status_code == 409
    response = await client.post(path, json=payload, headers=headers)
    assert response.status_code == 200, response.text
    approved = DatasetRevision.model_validate(response.json())
    before = await workspace(client)
    replay = await client.post(path, json=payload, headers=headers)
    assert replay.json() == approved.model_dump(mode="json")
    assert await workspace(client) == before
    assert (await pipeline_preview(client, settings, fixture)).id == approved.id
    history = (await client.get(f"{PREFIX}/{preview.dataset_id}/history")).json()
    assert history[0]["record"]["properties"] == {"country": "GB"}
    assert history[1]["record"]["properties"] == {}
    summaries = (await client.get(REFERENCES)).json()
    assert all(item["manifest"]["revision_id"] != approved.id for item in summaries)


async def test_join_pins_earlier_revision_after_reference_changes(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    fixture = await join_fixture(client, reference)
    later = DatasetFixture(
        source.dataset,
        source.mapping,
        await upload_csv(client, source.dataset, b"id,name,country\n001,Ada,AU\n"),
    )
    updated = await approve(client, await finish_preview(client, settings, later))
    summary = (await client.get(f"{REFERENCES}/{source.dataset.id}/{reference.id}")).json()
    assert summary["newer_revision_id"] == updated.id
    assert summary["row_count"] == 2
    preview = await pipeline_preview(client, settings, fixture)
    assert preview.status == "ready", preview.errors
    assert preview.reference_manifest and preview.reference_manifest.revision_id == reference.id
    assert preview.transformed_sample_rows[0].values["reference_country"] == "GB"


async def test_join_resolves_transformed_e8_reference(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source = await pipeline_people(client)
    reference = await publish_pipeline(client, await pipeline_preview(client, settings, source))
    fixture = await join_fixture(client, reference)
    preview = await pipeline_preview(client, settings, fixture)
    assert preview.status == "ready", preview.errors
    assert preview.reference_manifest and preview.reference_manifest.engine_version == "1"
    assert preview.reference_manifest.output_sha256 == reference.output_sha256
    assert preview.transformed_sample_rows[0].values["reference_country"] == "GB"


async def test_recipe_save_rejects_unapproved_reference(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source = await create_people(client)
    reference = await finish_preview(client, settings, source)
    response = await client.post(PIPELINES, json={"name": "Invalid", "request_id": str(uuid4())})
    path = f"{PIPELINES}/{response.json()['id']}/versions"
    payload = {
        "request_id": str(uuid4()),
        "steps": [
            {
                "op": "join",
                "field": "id",
                "reference": {"dataset_id": source.dataset.id, "revision_id": reference.id},
                "outputs": {"country": "enriched"},
            }
        ],
    }
    assert (await client.post(path, json=payload)).status_code == 422
    assert (await client.get(path)).json() == []


async def test_join_approval_rechecks_eligibility_and_workspace_version(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a ready join preview drafted by local-developer.
    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    preview = await pipeline_preview(client, settings, await join_fixture(client, reference))
    payload = join_decision(preview).model_dump(mode="json")
    path = f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve"
    headers = org_fixture.APPROVER_HEADERS
    # When the drafter, then a second person in a read-only Team, approve it.
    own = await client.post(path, json=payload)
    await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
    read_only = await client.post(path, json=payload, headers=headers)
    # Then both are refused with the D9 reason.
    assert (own.status_code, own.json()) == (403, {"detail": SAME_PERSON})
    assert (read_only.status_code, read_only.json()) == (403, {"detail": HIGHER_TEAM_ONLY})
    # And an eligible approver still meets the workspace version check.
    await org_fixture.member(settings, org_fixture.APPROVER, "approver")
    other = await create_people(client)
    await approve(client, await finish_preview(client, settings, other))
    assert (await client.post(path, json=payload, headers=headers)).status_code == 409


async def test_missing_reference_rows_stay_absent_even_when_objects_survive(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source = await create_people(client)
    await approve(client, await finish_preview(client, settings, source))
    later = DatasetFixture(
        source.dataset,
        source.mapping,
        await upload_csv(client, source.dataset, b"id,name,country\n001,Ada,AU\n"),
    )
    reference = await approve(client, await finish_preview(client, settings, later))
    current = await workspace(client)
    assert current.ontology and len(current.ontology.objects) == 2
    fixture = await join_fixture(client, reference)
    uploaded = await upload_csv(
        client, fixture.dataset.dataset, b"id,name,country\na1,Account,001\na2,Missing,002\n"
    )
    fixture = PipelineFixture(
        DatasetFixture(fixture.dataset.dataset, fixture.dataset.mapping, uploaded), fixture.pipeline
    )
    preview = await pipeline_preview(client, settings, fixture)
    assert preview.status == "ready", preview.errors
    assert preview.transformed_sample_rows[0].values["reference_country"] == "AU"
    assert "reference_country" not in preview.transformed_sample_rows[1].values
    assert preview.pipeline_run and preview.pipeline_run.join
    assert preview.pipeline_run.join.unmatched_rows == [2]


async def test_join_preview_rejects_relationship_target(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    from test_dataset_relationships import relationship_fixture

    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    fixture = await join_fixture(client, reference)
    links = await relationship_fixture(client, settings)
    response = await client.post(
        f"{PREFIX}/{links.dataset.id}/previews",
        json={
            "upload_id": links.upload.id,
            "mapping_version": links.mapping.version,
            "expected_version": (await workspace(client)).meta.version,
            "request_id": str(uuid4()),
            "pipeline": {"pipeline_id": fixture.pipeline.pipeline_id, "version": 1},
        },
    )
    assert response.status_code == 422, response.text
    assert (await client.get(f"{PREFIX}/{links.dataset.id}/revisions")).json() == []
