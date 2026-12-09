from collections.abc import Mapping
from dataclasses import dataclass
from uuid import uuid4

import httpx
import org_fixture
from test_dataset_support import PREFIX, DatasetFixture, create_people, workspace

from harbor.config import Settings
from harbor.dataset_contracts import DatasetRevision, MappingVersion, RevisionDecision
from harbor.pipeline_contracts import Pipeline, PipelineRef, PipelineVersion
from harbor.worker import run_worker

PIPELINES = "/api/pipelines"


@dataclass(frozen=True, slots=True)
class PipelineFixture:
    dataset: DatasetFixture
    pipeline: PipelineVersion


async def pipeline_people(client: httpx.AsyncClient) -> PipelineFixture:
    dataset = await create_people(client, b"id,name,country\n001, Ada , gb \n002, Bea , us \n")
    response = await client.post(
        PIPELINES, json={"name": "Country codes", "request_id": str(uuid4())}
    )
    assert response.status_code == 201, response.text
    pipeline = Pipeline.model_validate(response.json())
    response = await client.post(
        f"{PIPELINES}/{pipeline.id}/versions",
        json={
            "steps": [
                {"op": "trim", "field": "name", "output": "clean_name"},
                {"op": "trim", "field": "country", "output": "trim_country"},
                {"op": "uppercase", "field": "trim_country", "output": "country_code"},
            ],
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    version = PipelineVersion.model_validate(response.json())
    response = await client.post(
        f"{PREFIX}/{dataset.dataset.id}/mappings",
        json={
            "source_id_field": "id",
            "display_name_field": "clean_name",
            "properties": {"country_code": "country"},
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    mapping = MappingVersion.model_validate(response.json())
    return PipelineFixture(DatasetFixture(dataset.dataset, mapping, dataset.upload), version)


async def pipeline_preview(
    client: httpx.AsyncClient, settings: Settings, fixture: PipelineFixture
) -> DatasetRevision:
    current = await workspace(client)
    response = await client.post(
        f"{PREFIX}/{fixture.dataset.dataset.id}/previews",
        json={
            "upload_id": fixture.dataset.upload.id,
            "mapping_version": fixture.dataset.mapping.version,
            "expected_version": current.meta.version,
            "request_id": str(uuid4()),
            "pipeline": {
                "pipeline_id": fixture.pipeline.pipeline_id,
                "version": fixture.pipeline.version,
            },
        },
    )
    assert response.status_code == 202, response.text
    value = DatasetRevision.model_validate(response.json())
    if value.status != "approved":
        await run_worker(settings, once=True)
        response = await client.get(f"{PREFIX}/{value.dataset_id}/revisions/{value.id}")
        assert response.status_code == 200, response.text
        value = DatasetRevision.model_validate(response.json())
    return value


def pipeline_decision(value: DatasetRevision) -> RevisionDecision:
    assert value.pipeline
    return RevisionDecision(
        source_sha256=value.source_sha256,
        mapping_version=value.mapping_version,
        preview_digest=value.preview_digest,
        expected_version=value.expected_version,
        request_id=uuid4(),
        acknowledged=True,
        pipeline=PipelineRef.model_validate(value.pipeline),
        engine_version=value.engine_version,
        output_sha256=value.output_sha256,
    )


async def publish_pipeline(
    client: httpx.AsyncClient,
    value: DatasetRevision,
    *,
    headers: Mapping[str, str] | None = org_fixture.APPROVER_HEADERS,
) -> DatasetRevision:
    response = await client.post(
        f"{PREFIX}/{value.dataset_id}/revisions/{value.id}/approve",
        json=pipeline_decision(value).model_dump(mode="json"),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return DatasetRevision.model_validate(response.json())
