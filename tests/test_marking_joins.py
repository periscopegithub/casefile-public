import json
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from join_api_support import join_decision, join_fixture
from object_set_seed import user_client
from pipeline_support import PipelineFixture, pipeline_people, pipeline_preview, publish_pipeline
from test_dataset_support import PREFIX, DatasetFixture, upload_csv, workspace

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import DatasetRevision, MappingVersion
from harbor.ids import stable_id
from harbor.pipeline_lineage import transformed_evidence_id
from harbor.schemas import Workspace

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("dataset_lab")]
pytest_plugins = ["test_dataset_support"]
INVESTIGATOR = "join-investigator"
JOINED_ROWS: Final = (
    b'id,name,country,extra\na1,Account,001,"{""k"":1}"\na2,Unknown,999,"{""k"":2}"\n'
)


async def run(settings: Settings, task: Any) -> Any:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            return await task(session)
    finally:
        await database.close()


async def mark_reference(settings: Settings, upload_id: str) -> None:
    async def mark(session: Any) -> None:
        await org_fixture.add_member(session, INVESTIGATOR, "investigator")
        secret = await org_fixture.register_source(session, "Secret", readers=(org_store.ROOT.id,))
        await org_fixture.move_to_source(session, "upload", [upload_id], secret)

    await run(settings, mark)


def revision_rows(revision: DatasetRevision) -> list[str]:
    rows = [
        stable_id(revision.id, change.source_id, "source")
        for change in revision.changes
        if change.status in {"new", "changed"}
    ]
    return [*rows, *map(transformed_evidence_id, rows)]


async def hide_reference(settings: Settings, reference: DatasetRevision) -> str:
    """Move the reference into a source that only the root Team and the helper approver read."""

    async def hide(session: Any) -> str:
        await org_fixture.add_member(session, INVESTIGATOR, "investigator")
        approvers = await org_fixture.approvers(session)
        assert approvers is not None
        secret = await org_fixture.register_source(
            session, "Secret", readers=(org_store.ROOT.id, approvers.id)
        )
        await org_fixture.move_to_source(session, "upload", [reference.upload_id], secret)
        await org_fixture.move_to_source(session, "evidence", revision_rows(reference), secret)
        return secret

    return await run(settings, hide)


async def join_with_metadata(
    client: httpx.AsyncClient, reference: DatasetRevision
) -> PipelineFixture:
    joined = await join_fixture(client, reference)
    dataset = joined.dataset.dataset
    upload = await upload_csv(client, dataset, JOINED_ROWS)
    response = await client.post(
        f"{PREFIX}/{dataset.id}/mappings",
        json={
            "source_id_field": "id",
            "display_name_field": "name",
            "properties": {"reference_country": "country", "extra": "metadata"},
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    mapping = MappingVersion.model_validate(response.json())
    return PipelineFixture(DatasetFixture(dataset, mapping, upload), joined.pipeline)


async def test_a_preview_cannot_join_a_hidden_reference(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    reference = await publish_pipeline(
        client, await pipeline_preview(client, settings, await pipeline_people(client))
    )
    fixture = await join_fixture(client, reference)
    await mark_reference(settings, reference.upload_id)
    current = await workspace(client)

    def body(pipeline: dict[str, Any]) -> dict[str, Any]:
        return {
            "upload_id": fixture.dataset.upload.id,
            "mapping_version": fixture.dataset.mapping.version,
            "expected_version": current.meta.version,
            "request_id": str(uuid4()),
            "pipeline": pipeline,
        }

    pipeline = {"pipeline_id": fixture.pipeline.pipeline_id, "version": fixture.pipeline.version}
    path = f"{PREFIX}/{fixture.dataset.dataset.id}/previews"
    async with user_client(settings, INVESTIGATOR) as investigator:
        hidden = await investigator.post(path, json=body(pipeline))
    assert (hidden.status_code, hidden.json()) == (404, {"detail": "Revision not found"})
    allowed = await client.post(path, json=body(pipeline))
    assert allowed.status_code == 202, allowed.text


async def test_an_unapproved_join_preview_over_a_hidden_reference_is_hidden(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    reference = await publish_pipeline(
        client, await pipeline_preview(client, settings, await pipeline_people(client))
    )
    preview = await pipeline_preview(client, settings, await join_fixture(client, reference))
    assert preview.status == "ready"
    assert preview.changes
    await mark_reference(settings, reference.upload_id)
    base = f"{PREFIX}/{preview.dataset_id}/revisions"
    async with user_client(settings, INVESTIGATOR) as investigator:
        listed = await investigator.get(base)
        detail = await investigator.get(f"{base}/{preview.id}")
        unknown = await investigator.get(f"{base}/{uuid4()}")
    assert preview.id not in {r["id"] for r in listed.json()}
    assert (detail.status_code, detail.text) == (unknown.status_code, unknown.text)
    assert detail.status_code == 404
    assert (await client.get(f"{base}/{preview.id}")).status_code == 200


async def test_an_approved_join_keeps_the_references_rows_and_values_in_the_references_source(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a reference whose upload and rows sit in a source the investigator can't read
    reference = await publish_pipeline(
        client, await pipeline_preview(client, settings, await pipeline_people(client))
    )
    fixture = await join_fixture(client, reference)
    secret = await hide_reference(settings, reference)
    # When local-developer, who reads it, joins her own upload against it,
    # and the helper approver, who reads it too, approves the join
    preview = await pipeline_preview(client, settings, fixture)
    approved = await client.post(
        f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve",
        json=join_decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert approved.status_code == 200, approved.text
    # Then the copies of the reference rows carry the reference upload's source
    held = await workspace(client)
    copied = f"Reference source row · {reference.dataset_id} · "
    copies = {e.id: e for e in held.evidence if e.title.startswith(copied)}
    assert copies
    assert {e.data_source_id for e in copies.values()} == {secret}
    # And the joined rows stay in the joining upload's source without the reference's values
    joined = [e for e in held.evidence if e.id in set(revision_rows(preview))]
    assert len(joined) == len(revision_rows(preview)) == 4
    assert {e.data_source_id for e in joined} == {fixture.dataset.upload.data_source_id}
    assert fixture.dataset.upload.data_source_id == org_store.ROOT.id
    assert all("reference_country" not in json.loads(e.content) for e in joined)
    # And a value derived from the reference has no proof, only its lineage
    assert held.ontology is not None
    derived = {
        a.id: a
        for a in held.ontology.assertions
        if a.metadata.get("revision_id") == preview.id and a.property_name == "country"
    }
    assert [a.value for a in derived.values()] == ["GB"]
    for candidate in derived.values():
        lineage = candidate.metadata["transformation"]
        assert candidate.source is None
        assert isinstance(lineage, dict) and "join" in lineage
    found = (await client.get("/api/search", params={"q": "Ada"})).json()
    assert set(copies) <= {item["id"] for item in found}
    # And the investigator reads none of the reference's rows or values in any evidence
    async with user_client(settings, INVESTIGATOR) as investigator:
        seen = Workspace.model_validate((await investigator.get("/api/workspace")).json())
        searched = (await investigator.get("/api/search", params={"q": "Ada"})).json()
    shown = {e.id: e for e in seen.evidence}
    assert not set(copies) & set(shown)
    assert set(revision_rows(preview)) <= set(shown)
    assert not [
        e.id
        for e in shown.values()
        if " Ada " in e.content or " gb " in e.content or "reference_country" in e.content
    ]
    assert searched == []
    assert seen.ontology is not None
    hers = [a for a in seen.ontology.assertions if a.id in derived]
    assert [a.value for a in hers] == ["GB"]
    assert all(a.source is None and "transformation" not in a.metadata for a in hers)


async def test_a_values_lineage_through_a_join_across_sources_answers_like_its_revision(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a reference whose upload and rows sit in a source the investigator can't read
    reference = await publish_pipeline(
        client, await pipeline_preview(client, settings, await pipeline_people(client))
    )
    fixture = await join_with_metadata(client, reference)
    await hide_reference(settings, reference)
    # And local-developer's join of her own upload, whose metadata comes straight from its own
    # rows, approved by the helper approver
    preview = await pipeline_preview(client, settings, fixture)
    approved = await client.post(
        f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}/approve",
        json=join_decision(preview).model_dump(mode="json"),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert approved.status_code == 200, approved.text
    account = stable_id(preview.dataset_id, "a1")
    metadata = stable_id(preview.id, "a1", "metadata")
    lineage = f"/api/objects/{account}/assertions/{metadata}/lineage"
    # When the investigator, who reads her upload but not the reference, opens the account, the
    # revision and the lineage of its metadata
    async with user_client(settings, INVESTIGATOR) as investigator:
        detail = await investigator.get(f"/api/objects/{account}")
        revision = await investigator.get(f"{PREFIX}/{preview.dataset_id}/revisions/{preview.id}")
        hidden = await investigator.get(lineage)
        unknown = await investigator.get(f"/api/objects/{account}/assertions/no-such-id/lineage")
    # Then he reads the value, but its lineage answers him as the revision does, as for something
    # that does not exist
    assert detail.status_code == 200, detail.text
    assert [
        (c["id"], c["value"])
        for c in detail.json()["assertions"]
        if c["property_name"] == "metadata"
    ] == [(metadata, {"k": 1})]
    assert (revision.status_code, revision.json()) == (404, {"detail": "Revision not found"})
    assert (hidden.status_code, hidden.content) == (404, unknown.content)
    assert hidden.json() == {"detail": "Assertion not found"}
    # And local-developer, who reads the reference, reads the lineage with the join it came through
    shown = await client.get(lineage)
    assert shown.status_code == 200, shown.text
    assert shown.json()["revision"]["reference_manifest"]["revision_id"] == reference.id
