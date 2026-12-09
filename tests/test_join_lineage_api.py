import httpx
import org_fixture
import pytest
from join_api_support import join_decision, join_fixture
from pipeline_support import pipeline_people, pipeline_preview, publish_pipeline
from test_dataset_support import PREFIX, role, workspace

from harbor.config import Settings
from harbor.property_lineage import AssertionLineage

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]


async def test_published_join_lineage_resolves_both_sources_for_viewer(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    reference = await publish_pipeline(
        client, await pipeline_preview(client, settings, await pipeline_people(client))
    )
    preview = await pipeline_preview(client, settings, await join_fixture(client, reference))
    response = await client.post(
        f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve",
        json=join_decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    current = await workspace(client)
    assert current.ontology
    assertion = next(
        a for a in current.ontology.assertions if a.metadata.get("revision_id") == preview.id
    )
    await role(settings, "investigator")
    path = f"/api/objects/{assertion.object_id}/assertions/{assertion.id}/lineage"
    response = await client.get(path)
    assert response.status_code == 200, response.text
    lineage = AssertionLineage.model_validate(response.json())
    assert lineage.transformation and lineage.transformation.join
    assert lineage.join_reference and lineage.join_reference.pipeline
    assert reference.pipeline is not None
    assert lineage.join_reference.pipeline.version == reference.pipeline.version
    assert lineage.join_reference.pipeline.engine_version == "1"
    assert lineage.transformation.join.reference.revision_id == reference.id
    sources = {source.id: source for source in current.evidence}
    primary = lineage.transformation.raw_source
    joined = lineage.transformation.join.raw_source
    assert primary.quote in sources[primary.evidence_id].content
    assert joined.quote in sources[joined.evidence_id].content
    assert sources[joined.evidence_id].file_sha256 == reference.source_sha256
