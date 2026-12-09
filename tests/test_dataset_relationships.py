from uuid import uuid4

import httpx
import org_fixture
import pytest
from test_dataset_support import (
    PREFIX,
    DatasetFixture,
    approve,
    create_people,
    decision,
    finish_preview,
    upload_csv,
    workspace,
)

from harbor.config import Settings
from harbor.dataset_contracts import Dataset, MappingVersion
from harbor.schemas import graph_entities

pytestmark = pytest.mark.anyio
pytest_plugins = ["test_dataset_support"]


async def relationship_fixture(client: httpx.AsyncClient, settings: Settings) -> DatasetFixture:
    people = await create_people(client)
    await approve(client, await finish_preview(client, settings, people))
    organization = Dataset.model_validate(
        (
            await client.post(
                PREFIX,
                json={
                    "name": "Organizations",
                    "kind": "object",
                    "type_id": "organization",
                    "request_id": str(uuid4()),
                },
            )
        ).json()
    )
    mapping = MappingVersion.model_validate(
        (
            await client.post(
                f"{PREFIX}/{organization.id}/mappings",
                json={
                    "source_id_field": "id",
                    "display_name_field": "name",
                    "request_id": str(uuid4()),
                },
            )
        ).json()
    )
    upload = await upload_csv(client, organization, b"id,name\norg1,Acme\norg2,Other\n")
    await approve(
        client,
        await finish_preview(client, settings, DatasetFixture(organization, mapping, upload)),
    )
    links = Dataset.model_validate(
        (
            await client.post(
                PREFIX,
                json={
                    "name": "Employment",
                    "kind": "relationship",
                    "type_id": "employed",
                    "request_id": str(uuid4()),
                },
            )
        ).json()
    )
    mapping = MappingVersion.model_validate(
        (
            await client.post(
                f"{PREFIX}/{links.id}/mappings",
                json={
                    "source_id_field": "id",
                    "source": {"dataset_id": people.dataset.id, "field": "person"},
                    "target": {"dataset_id": organization.id, "field": "org"},
                    "request_id": str(uuid4()),
                },
            )
        ).json()
    )
    upload = await upload_csv(client, links, b"id,person,org\nrel1,001,org1\n")
    return DatasetFixture(links, mapping, upload)


async def test_directed_relationship_has_original_provenance(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await relationship_fixture(client, settings)
    preview = await finish_preview(client, settings, fixture)
    assert preview.status == "ready"
    await approve(client, preview)
    value = await workspace(client)
    assert value.ontology and len(value.ontology.links) == 1
    link = value.ontology.links[0]
    objects = {o.id: o for o in value.ontology.objects}
    assert objects[link.source_id].name == "Ada" and objects[link.target_id].name == "Acme"
    assert link.source and link.source.quote in next(
        e.content for e in value.evidence if e.id == link.source.evidence_id
    )


@pytest.mark.parametrize(
    "raw", [b"id,person,org\nrel1,001,org2\n", b"id,person,org\nrel1,missing,org1\n"]
)
async def test_endpoint_changes_and_unresolved_endpoints_block(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None, raw: bytes
) -> None:
    fixture = await relationship_fixture(client, settings)
    await approve(client, await finish_preview(client, settings, fixture))
    before = await workspace(client)
    upload = await upload_csv(client, fixture.dataset, raw)
    preview = await finish_preview(
        client, settings, DatasetFixture(fixture.dataset, fixture.mapping, upload)
    )
    assert preview.status == "blocked" and preview.errors
    after = await workspace(client)
    assert after.ontology == before.ontology and after.evidence == before.evidence
    assert after.meta == before.meta


async def test_wrong_direction_is_rejected_against_declared_pairs(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await relationship_fixture(client, settings)
    mapping = fixture.mapping
    assert mapping.source and mapping.target
    request = {
        "source_id_field": "id",
        "source": mapping.target.model_dump(),
        "target": mapping.source.model_dump(),
        "request_id": str(uuid4()),
    }
    revised = MappingVersion.model_validate(
        (await client.post(f"{PREFIX}/{fixture.dataset.id}/mappings", json=request)).json()
    )
    preview = await finish_preview(
        client, settings, DatasetFixture(fixture.dataset, revised, fixture.upload)
    )
    assert preview.status == "blocked" and "direction" in preview.errors[0].message


async def test_rejection_keeps_staging_outside_workspace_evidence(
    client: httpx.AsyncClient, settings: Settings, dataset_lab: None
) -> None:
    fixture = await create_people(client)
    preview = await finish_preview(client, settings, fixture)
    endpoint = f"{PREFIX}/{fixture.dataset.id}/revisions/{preview.id}/reject"
    request = decision(preview).model_dump(mode="json")
    headers = org_fixture.APPROVER_HEADERS
    rejected = await client.post(endpoint, json=request, headers=headers)
    assert rejected.json()["status"] == "rejected"
    assert (await client.post(endpoint, json=request, headers=headers)).status_code == 200
    value = await workspace(client)
    assert graph_entities(value.ontology) == [] and value.evidence == []
    assert sum(a.operation == "dataset.rejected" for a in value.audit) == 1
