from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

import httpx
import org_fixture
import pytest

from harbor.config import Settings
from harbor.database import Database
from harbor.dataset_contracts import (
    Dataset,
    DatasetRevision,
    DatasetUpload,
    MappingVersion,
    RevisionDecision,
)
from harbor.ontology_contracts import (
    EndpointPair,
    LinkType,
    ObjectType,
    OntologySnapshot,
    PropertyDefinition,
)
from harbor.ontology_writes import Cause
from harbor.schemas import Workspace, WorkspaceMeta
from harbor.store import save_workspace_with_ontology
from harbor.worker import run_worker

TEST_CAUSE = Cause("test", "setup", "test")

PREFIX = "/api/datasets"


@pytest.fixture
async def dataset_lab(settings: Settings) -> None:
    settings.cloudflare_free_plan_confirmed = False
    settings.nvidia_free_plan_confirmed = False
    database = Database(settings)
    properties = [
        PropertyDefinition(name="country", label="Country", kind="text", nullable=True),
        PropertyDefinition(name="metadata", label="Metadata", kind="json", nullable=True),
    ]
    try:
        async with database.sessions.begin() as session:
            await save_workspace_with_ontology(
                session,
                Workspace(
                    meta=WorkspaceMeta(title="Import Lab", description="Synthetic test"),
                    evidence=[],
                    hypotheses=[],
                    ontology=OntologySnapshot(
                        object_types=[
                            ObjectType(id="person", label="Person", properties=properties),
                            ObjectType(id="organization", label="Organization", properties=[]),
                        ],
                        link_types=[
                            LinkType(
                                id="employed",
                                label="Employed by",
                                directional=True,
                                allowed_pairs=[
                                    EndpointPair(source="person", target="organization")
                                ],
                            )
                        ],
                        objects=[],
                        assertions=[],
                        links=[],
                    ),
                ),
                TEST_CAUSE,
            )
            await org_fixture.add_member(session, "local-developer", "reviewer")
            await org_fixture.add_member(session, org_fixture.APPROVER, "approver")
    finally:
        await database.close()


@dataclass(frozen=True, slots=True)
class DatasetFixture:
    dataset: Dataset
    mapping: MappingVersion
    upload: DatasetUpload


async def create_people(
    client: httpx.AsyncClient, raw: bytes = b"id,name,country\n001,Ada,GB\n002,Bea,US\n"
) -> DatasetFixture:
    response = await client.post(
        PREFIX,
        json={"name": "People", "kind": "object", "type_id": "person", "request_id": str(uuid4())},
    )
    assert response.status_code == 201, response.text
    dataset = Dataset.model_validate(response.json())
    response = await client.post(
        f"{PREFIX}/{dataset.id}/mappings",
        json={
            "source_id_field": "id",
            "display_name_field": "name",
            "properties": {"country": "country"},
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 201, response.text
    mapping = MappingVersion.model_validate(response.json())
    upload = await upload_csv(client, dataset, raw)
    return DatasetFixture(dataset, mapping, upload)


async def upload_csv(client: httpx.AsyncClient, dataset: Dataset, raw: bytes) -> DatasetUpload:
    response = await client.post(
        f"{PREFIX}/{dataset.id}/uploads?filename=people.csv",
        content=raw,
        headers={"Content-Type": "text/csv"},
    )
    assert response.status_code == 201, response.text
    return DatasetUpload.model_validate(response.json())


async def queue(client: httpx.AsyncClient, fixture: DatasetFixture) -> DatasetRevision:
    workspace = Workspace.model_validate((await client.get("/api/workspace")).json())
    response = await client.post(
        f"{PREFIX}/{fixture.dataset.id}/previews",
        json={
            "upload_id": fixture.upload.id,
            "mapping_version": fixture.mapping.version,
            "expected_version": workspace.meta.version,
            "request_id": str(uuid4()),
        },
    )
    assert response.status_code == 202, response.text
    return DatasetRevision.model_validate(response.json())


async def finish_preview(
    client: httpx.AsyncClient, settings: Settings, fixture: DatasetFixture
) -> DatasetRevision:
    value = await queue(client, fixture)
    await run_worker(settings, once=True)
    response = await client.get(f"{PREFIX}/{fixture.dataset.id}/revisions/{value.id}")
    assert response.status_code == 200, response.text
    return DatasetRevision.model_validate(response.json())


def decision(value: DatasetRevision) -> RevisionDecision:
    return RevisionDecision(
        source_sha256=value.source_sha256,
        mapping_version=value.mapping_version,
        preview_digest=value.preview_digest,
        expected_version=value.expected_version,
        request_id=uuid4(),
        acknowledged=True,
    )


async def approve(
    client: httpx.AsyncClient,
    value: DatasetRevision,
    *,
    headers: Mapping[str, str] | None = org_fixture.APPROVER_HEADERS,
) -> DatasetRevision:
    response = await client.post(
        f"{PREFIX}/{value.dataset_id}/revisions/{value.id}/approve",
        json=decision(value).model_dump(mode="json"),
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return DatasetRevision.model_validate(response.json())


async def workspace(client: httpx.AsyncClient) -> Workspace:
    return Workspace.model_validate((await client.get("/api/workspace")).json())


async def role(settings: Settings, value: Literal["viewer", "investigator", "reviewer"]) -> None:
    await org_fixture.member(settings, "local-developer", value)
