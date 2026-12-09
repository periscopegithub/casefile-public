from typing import Literal
from uuid import uuid4

import httpx
import org_fixture
import pytest
from join_api_support import join_decision, join_fixture
from pipeline_support import PIPELINES, pipeline_preview
from test_dataset_support import PREFIX, approve, create_people, finish_preview, workspace
from test_pipeline_recovery import enqueue

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import DatasetRevision, PreviewResult
from harbor.dataset_preview import PreviewContext, preview_digest
from harbor.dataset_records import get_dataset, get_mapping, get_upload
from harbor.dataset_rows import DatasetRevisionRow
from harbor.store import load_workspace
from harbor.worker import run_worker

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]


@pytest.mark.parametrize("phase", ["worker", "approval"])
@pytest.mark.parametrize("tamper", ["original", "preview", "manifest"])
async def test_changed_reference_inputs_block_processing_or_publication(
    client: httpx.AsyncClient,
    settings: Settings,
    phase: Literal["worker", "approval"],
    tamper: Literal["original", "preview", "manifest"],
) -> None:
    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    fixture = await join_fixture(client, reference)
    revision = (
        await enqueue(client, fixture)
        if phase == "worker"
        else await pipeline_preview(client, settings, fixture)
    )
    before = await workspace(client)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            if tamper == "original":
                (settings.data_dir / "evidence" / source.upload.source_sha256).write_bytes(
                    b"id,name,country\n001,Tampered,ZZ\n"
                )
            elif tamper == "preview":
                row = await session.get(DatasetRevisionRow, reference.id)
                assert row
                stored = PreviewResult.model_validate_json(row.preview_json)
                row.preview_json = stored.model_copy(update={"records": []}).model_dump_json()
            else:
                row = await session.get(DatasetRevisionRow, revision.id)
                assert row and revision.reference_manifest
                value = revision.model_copy(
                    update={
                        "reference_manifest": revision.reference_manifest.model_copy(
                            update={"snapshot_sha256": "0" * 64}
                        )
                    }
                )
                row.payload_json = value.model_dump_json()
    finally:
        await database.close()
    endpoint = f"{PREFIX}/{revision.dataset_id}/revisions/{revision.id}"
    if phase == "worker":
        await run_worker(settings, once=True)
        assert (await client.get(endpoint)).json()["status"] == "failed"
    else:
        response = await client.post(
            endpoint + "/approve",
            json=join_decision(revision).model_dump(mode="json"),
            headers=org_fixture.APPROVER_HEADERS,
        )
        assert response.status_code in {409, 422}, response.text
        assert await workspace(client) == before
    assert (await client.get(f"{PREFIX}/{revision.dataset_id}/history")).json() == []


async def test_join_derived_reference_and_unknown_reference_field_are_rejected(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    fixture = await join_fixture(client, reference)
    preview = await pipeline_preview(client, settings, fixture)
    response = await client.post(
        f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve",
        json=join_decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    approved = DatasetRevision.model_validate(response.json())
    path = f"{PIPELINES}/{fixture.pipeline.pipeline_id}/versions"
    for revision, field in [(approved, "country"), (reference, "nonexistent")]:
        payload = {
            "request_id": str(uuid4()),
            "steps": [
                {
                    "op": "join",
                    "field": "country",
                    "outputs": {field: "enriched"},
                    "reference": {"dataset_id": revision.dataset_id, "revision_id": revision.id},
                }
            ],
        }
        response = await client.post(path, json=payload)
        assert response.status_code == 422, response.text
    assert len((await client.get(path)).json()) == 1


async def test_reference_replay_rejects_forged_preview_even_with_matching_digest(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    source = await create_people(client)
    reference = await approve(client, await finish_preview(client, settings, source))
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(DatasetRevisionRow, reference.id)
            assert row
            stored = PreviewResult.model_validate_json(row.preview_json)
            forged = stored.model_copy(
                update={
                    "records": [
                        stored.records[0].model_copy(update={"properties": {"country": "ZZ"}}),
                        *stored.records[1:],
                    ]
                }
            )
            dataset = await get_dataset(session, reference.dataset_id)
            current = await load_workspace(session)
            assert current.ontology
            context = PreviewContext(
                dataset=dataset,
                upload=await get_upload(session, dataset, reference.upload_id),
                mapping=await get_mapping(session, dataset, reference.mapping_version),
                ontology=current.ontology,
                identities=[],
            )
            row.preview_json = forged.model_dump_json()
            row.payload_json = reference.model_copy(
                update={
                    "preview_digest": preview_digest(context, forged, reference.expected_version)
                }
            ).model_dump_json()
    finally:
        await database.close()
    response = await client.get(f"/api/join-references/{source.dataset.id}/{reference.id}")
    assert response.status_code == 422, response.text
