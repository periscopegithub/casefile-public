from typing import Final, Literal, TypeAlias, assert_never, get_args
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
from test_dataset_relationships import relationship_fixture
from test_dataset_support import PREFIX, DatasetFixture, upload_csv, workspace

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import DatasetRevision, MappingVersion, PreviewResult, SaveMapping
from harbor.dataset_rows import DatasetRevisionRow
from harbor.pipeline_contracts import (
    FilterStep,
    LookupStep,
    Pipeline,
    PipelineStep,
    PipelineVersion,
    SavePipelineVersion,
    TrimStep,
)

pytestmark: Final = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins: Final = ["test_dataset_support"]
RelationshipCase: TypeAlias = Literal[
    "valid",
    "derived_id",
    "derived_endpoint",
    "overwrite",
    "unresolved",
    "direction",
    "type",
    "blank_endpoint",
]


async def save_steps(client: httpx.AsyncClient, steps: list[PipelineStep]) -> PipelineVersion:
    response = await client.post(PIPELINES, json={"name": "Security", "request_id": str(uuid4())})
    assert response.status_code == 201, response.text
    pipeline = Pipeline.model_validate(response.json())
    response = await client.post(
        f"{PIPELINES}/{pipeline.id}/versions",
        json=SavePipelineVersion(steps=steps, request_id=uuid4()).model_dump(mode="json"),
    )
    assert response.status_code == 201, response.text
    return PipelineVersion.model_validate(response.json())


async def blocked_preview(
    client: httpx.AsyncClient,
    settings: Settings,
    fixture: PipelineFixture,
) -> DatasetRevision:
    before = await workspace(client)
    preview = await pipeline_preview(client, settings, fixture)
    assert preview.status == "blocked", preview.errors
    assert preview.errors and preview.counts["errors"] >= 1
    response = await client.post(
        f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve",
        json=pipeline_decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 409, response.text
    after = await workspace(client)
    assert (after.meta, after.ontology, after.evidence) == (
        before.meta,
        before.ontology,
        before.evidence,
    )
    assert (await client.get(f"{PREFIX}/{preview.dataset_id}/history")).json() == []
    return preview


@pytest.mark.parametrize("scenario", get_args(RelationshipCase))
async def test_relationship_pipeline_security(
    client: httpx.AsyncClient,
    settings: Settings,
    scenario: RelationshipCase,
) -> None:
    # Given
    dataset = await relationship_fixture(client, settings)
    mapping = dataset.mapping
    assert mapping.source and mapping.target
    steps: list[PipelineStep] = [TrimStep(op="trim", field="person", output="clean_person")]
    raw = b"id,person,org\nrel1,001,org1\n"
    identity, source, target, ignored = "id", mapping.source, mapping.target, ["clean_person"]
    match scenario:
        case "valid":
            pass
        case "derived_id":
            identity, ignored = "clean_person", []
        case "derived_endpoint":
            source = source.model_copy(update={"field": "clean_person"})
            ignored = []
        case "overwrite":
            steps = [TrimStep(op="trim", field="person", output="org")]
            ignored = []
        case "unresolved":
            raw += b"rel2,missing,org1\n"
        case "direction":
            source, target = target, source
        case "type":
            source = target
        case "blank_endpoint":
            raw += b"rel2,,org1\n"
            steps.append(
                FilterStep(op="filter", field="id", mode="keep", predicate="equals", value="rel1")
            )
        case _:
            assert_never(scenario)
    revised = SaveMapping(
        source_id_field=identity,
        source=source,
        target=target,
        ignored_fields=ignored,
        request_id=uuid4(),
    )
    response = await client.post(
        f"{PREFIX}/{dataset.dataset.id}/mappings",
        json=revised.model_dump(mode="json"),
    )
    assert response.status_code == 201, response.text
    fixture = PipelineFixture(
        DatasetFixture(
            dataset.dataset,
            MappingVersion.model_validate(response.json()),
            await upload_csv(client, dataset.dataset, raw),
        ),
        await save_steps(client, steps),
    )
    # When
    if scenario != "valid":
        preview = await blocked_preview(client, settings, fixture)
        if scenario == "unresolved":
            assert preview.counts["new"] == 1
        if scenario in {"direction", "type"}:
            assert any("direction/types" in error.message for error in preview.errors)
        return
    preview = await pipeline_preview(client, settings, fixture)
    assert preview.status == "ready", preview.errors
    _ = await publish_pipeline(client, preview)
    # Then
    value = await workspace(client)
    assert value.ontology and len(value.ontology.links) == 1
    link = value.ontology.links[0]
    objects = {item.id: item for item in value.ontology.objects}
    assert (objects[link.source_id].name, objects[link.target_id].name) == ("Ada", "Acme")
    assert link.source and link.source.locator == "CSV row 2"


@pytest.mark.parametrize("scenario", ["duplicate", "lookup", "raw_field", "derived_field"])
async def test_whole_pipeline_blocks_invalid_or_unaccounted_data(
    client: httpx.AsyncClient,
    settings: Settings,
    scenario: Literal["duplicate", "lookup", "raw_field", "derived_field"],
) -> None:
    # Given
    fixture = await pipeline_people(client)
    steps = list(fixture.pipeline.steps)
    raw = b"id,name,country\n001, Ada , gb \n002, Bea , us \n"
    match scenario:
        case "duplicate":
            raw = raw.replace(b"002", b"001")
        case "lookup":
            steps[-1] = LookupStep(
                op="lookup", field="trim_country", output="country_code", values={"gb": "GB"}
            )
        case "raw_field":
            raw = b"id,name,country,extra\n001, Ada , gb ,unmapped\n"
        case "derived_field":
            steps.append(TrimStep(op="trim", field="name", output="unmapped_derived"))
        case _:
            assert_never(scenario)
    steps.append(
        FilterStep(op="filter", field="name", mode="keep", predicate="equals", value=" Ada ")
    )
    dataset = fixture.dataset
    fixture = PipelineFixture(
        DatasetFixture(
            dataset.dataset, dataset.mapping, await upload_csv(client, dataset.dataset, raw)
        ),
        await save_steps(client, steps),
    )
    # When
    preview = await blocked_preview(client, settings, fixture)
    # Then
    assert preview.counts == {"errors": 1}
    assert preview.changes == []
    expected = "unmapped" if scenario.endswith("_field") else scenario
    assert expected in preview.errors[0].message.lower()


async def test_unknown_pipeline_reference_is_denied(client: httpx.AsyncClient) -> None:
    # Given
    fixture = await pipeline_people(client)
    before = await workspace(client)
    endpoint = f"{PREFIX}/{fixture.dataset.dataset.id}/revisions"
    assert (await client.get(endpoint)).json() == []
    # When
    response = await client.post(
        f"{PREFIX}/{fixture.dataset.dataset.id}/previews",
        json={
            "upload_id": fixture.dataset.upload.id,
            "mapping_version": fixture.dataset.mapping.version,
            "expected_version": before.meta.version,
            "request_id": str(uuid4()),
            "pipeline": {"pipeline_id": str(uuid4()), "version": 1},
        },
    )
    # Then
    assert response.status_code == 404, response.text
    assert await workspace(client) == before
    assert (await client.get(endpoint)).json() == []


@pytest.mark.parametrize("tamper", ["preview", "output_hash", "run_hash"])
async def test_persisted_pipeline_tampering_rejects_approval(
    client: httpx.AsyncClient,
    settings: Settings,
    tamper: Literal["preview", "output_hash", "run_hash"],
) -> None:
    # Given
    fixture = await pipeline_people(client)
    preview = await pipeline_preview(client, settings, fixture)
    assert preview.status == "ready", preview.errors
    before = await workspace(client)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            row = await session.get(DatasetRevisionRow, preview.id)
            assert row
            match tamper:
                case "preview":
                    stored = PreviewResult.model_validate_json(row.preview_json)
                    row.preview_json = stored.model_copy(update={"records": []}).model_dump_json()
                case "output_hash":
                    preview = preview.model_copy(update={"output_sha256": "0" * 64})
                    row.payload_json = preview.model_dump_json()
                case "run_hash":
                    assert preview.pipeline_run
                    preview = preview.model_copy(
                        update={
                            "pipeline_run": preview.pipeline_run.model_copy(
                                update={"output_sha256": "0" * 64}
                            )
                        }
                    )
                    row.payload_json = preview.model_dump_json()
                case _:
                    assert_never(tamper)
    finally:
        await database.close()
    # When
    endpoint = f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}"
    response = await client.post(
        endpoint + "/approve",
        json=pipeline_decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    # Then
    assert response.status_code == (422 if tamper == "preview" else 409), response.text
    assert await workspace(client) == before
    assert (await client.get(endpoint)).json()["status"] == "ready"
    assert (await client.get(f"{PREFIX}/{preview.dataset_id}/history")).json() == []
