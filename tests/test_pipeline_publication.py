from hashlib import sha256
from uuid import uuid4

import httpx
import org_fixture
import pytest
from pipeline_support import (
    PIPELINES,
    PipelineFixture,
    pipeline_decision,
    pipeline_people,
    pipeline_preview,
    publish_pipeline,
)
from test_dataset_support import PREFIX, DatasetFixture, role, upload_csv, workspace

from harbor.config import Settings
from harbor.org_rules import HIGHER_TEAM_ONLY, SAME_PERSON
from harbor.pipeline_contracts import PipelineVersion
from harbor.property_lineage import AssertionLineage

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]


async def test_pipeline_publication_retains_raw_and_generated_sources(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await pipeline_people(client)
    preview = await pipeline_preview(client, settings, fixture)
    assert preview.status == "ready", preview.errors
    assert preview.pipeline_run and preview.pipeline_run.output_rows == 2
    assert (await workspace(client)).evidence == []
    approved = await publish_pipeline(client, preview)
    value = await workspace(client)
    assert value.ontology and len(value.ontology.objects) == 2
    assert {o.name for o in value.ontology.objects} == {"Ada", "Bea"}
    assert sorted(a.value for a in value.ontology.assertions if isinstance(a.value, str)) == [
        "Ada",
        "Bea",
        "GB",
        "US",
    ]
    for assertion in value.ontology.assertions:
        assert assertion.source is not None
        source = next(e for e in value.evidence if e.id == assertion.source.evidence_id)
        assert source.title.startswith("Transformation-derived")
        assert assertion.source.quote in source.content
        assert (
            sha256((settings.data_dir / "evidence" / source.file_sha256).read_bytes()).hexdigest()
            == source.file_sha256
        )
    for assertion in (a for a in value.ontology.assertions if a.property_name == "country"):
        endpoint = f"/api/objects/{assertion.object_id}/assertions/{assertion.id}/lineage"
        await role(settings, "investigator")
        response = await client.get(endpoint)
        assert response.status_code == 200, response.text
        lineage = AssertionLineage.model_validate(response.json())
        assert lineage.pipeline == fixture.pipeline and lineage.transformation
        assert lineage.transformation.input_fields == ["country"]
        raw = next(
            e for e in value.evidence if e.id == lineage.transformation.raw_source.evidence_id
        )
        assert lineage.transformation.raw_source.quote in raw.content
        assert raw.file_sha256 == fixture.dataset.upload.source_sha256
        await role(settings, "reviewer")
    before = await workspace(client)
    repeated = await pipeline_preview(client, settings, fixture)
    assert repeated.id == approved.id and await workspace(client) == before


async def test_recipe_revision_keeps_history_and_filter_does_not_delete(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await pipeline_people(client)
    await publish_pipeline(client, await pipeline_preview(client, settings, fixture))
    before = await workspace(client)
    version = await client.post(
        f"{PIPELINES}/{fixture.pipeline.pipeline_id}/versions",
        json={
            "steps": [
                *fixture.pipeline.model_dump(mode="json")["steps"],
                {
                    "op": "filter",
                    "field": "id",
                    "mode": "exclude",
                    "predicate": "equals",
                    "value": "002",
                },
            ],
            "request_id": str(uuid4()),
        },
    )
    assert version.status_code == 201, version.text
    upload = await upload_csv(
        client, fixture.dataset.dataset, b"id,name,country\n001, Ada , fr \n002, Bea , us \n"
    )
    revised = PipelineFixture(
        DatasetFixture(fixture.dataset.dataset, fixture.dataset.mapping, upload),
        PipelineVersion.model_validate(version.json()),
    )
    preview = await pipeline_preview(client, settings, revised)
    assert preview.status == "ready", preview.errors
    assert preview.counts["changed"] == 1 and preview.counts["missing"] == 1
    assert preview.pipeline_run and len(preview.pipeline_run.excluded_rows) == 1
    await publish_pipeline(client, preview)
    after = await workspace(client)
    assert after.ontology and before.ontology
    assert after.ontology.objects == [
        o.model_copy(update={"properties": {"country": "FR"}, "version": o.version + 1})
        if o.name == "Ada"
        else o
        for o in before.ontology.objects
    ]
    assert all(e in after.evidence for e in before.evidence)
    assert sorted(a.value for a in after.ontology.assertions if isinstance(a.value, str)) == [
        "Ada",
        "Bea",
        "FR",
        "GB",
        "US",
    ]


async def test_pipeline_review_binding_permissions_and_stale_preview(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await pipeline_people(client)
    first = await pipeline_preview(client, settings, fixture)
    second = await pipeline_preview(client, settings, fixture)
    endpoint = f"{PREFIX}/{first.dataset_id}/revisions/{first.id}/approve"
    payload = pipeline_decision(first).model_dump(mode="json")
    headers = org_fixture.APPROVER_HEADERS
    for field, wrong in [("output_sha256", "0" * 64), ("engine_version", "2"), ("pipeline", None)]:
        changed = {**payload, field: wrong}
        assert (await client.post(endpoint, json=changed, headers=headers)).status_code == 409
    own = await client.post(endpoint, json=payload)
    assert (own.status_code, own.json()) == (403, {"detail": SAME_PERSON})
    await org_fixture.member(settings, org_fixture.APPROVER, "investigator")
    read_only = await client.post(endpoint, json=payload, headers=headers)
    assert (read_only.status_code, read_only.json()) == (403, {"detail": HIGHER_TEAM_ONLY})
    await org_fixture.member(settings, org_fixture.APPROVER, "approver")
    assert (await client.post(endpoint, json=payload, headers=headers)).status_code == 200
    before = await workspace(client)
    assert (await client.post(endpoint, json=payload, headers=headers)).status_code == 200
    assert await workspace(client) == before
    response = await client.post(
        f"{PREFIX}/{second.dataset_id}/revisions/{second.id}/approve",
        json=pipeline_decision(second).model_dump(mode="json"),
        headers=headers,
    )
    assert response.status_code == 409
