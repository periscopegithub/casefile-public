from uuid import uuid4

import httpx
from pipeline_support import PIPELINES, PipelineFixture
from test_dataset_support import PREFIX, DatasetFixture, create_people

from harbor.dataset_contracts import DatasetRevision, MappingVersion, RevisionDecision
from harbor.pipeline_contracts import Pipeline, PipelineVersion


async def join_fixture(client: httpx.AsyncClient, reference: DatasetRevision) -> PipelineFixture:
    dataset = await create_people(client, b"id,name,country\na1,Account,001\na2,Unknown,999\n")
    response = await client.post(PIPELINES, json={"name": "Enrichment", "request_id": str(uuid4())})
    assert response.status_code == 201, response.text
    pipeline = Pipeline.model_validate(response.json())
    response = await client.post(
        f"{PIPELINES}/{pipeline.id}/versions",
        json={
            "request_id": str(uuid4()),
            "steps": [
                {
                    "op": "join",
                    "field": "country",
                    "mode": "left",
                    "reference": {"dataset_id": reference.dataset_id, "revision_id": reference.id},
                    "outputs": {"country": "reference_country"},
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    version = PipelineVersion.model_validate(response.json())
    response = await client.post(
        f"{PREFIX}/{dataset.dataset.id}/mappings",
        json={
            "source_id_field": "id",
            "display_name_field": "name",
            "properties": {"reference_country": "country"},
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    mapping = MappingVersion.model_validate(response.json())
    return PipelineFixture(DatasetFixture(dataset.dataset, mapping, dataset.upload), version)


def join_decision(value: DatasetRevision) -> RevisionDecision:
    return RevisionDecision(
        source_sha256=value.source_sha256,
        mapping_version=value.mapping_version,
        preview_digest=value.preview_digest,
        expected_version=value.expected_version,
        request_id=uuid4(),
        acknowledged=True,
        pipeline=value.pipeline,
        engine_version=value.engine_version,
        output_sha256=value.output_sha256,
        reference_manifest=value.reference_manifest,
    )
