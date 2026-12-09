from collections.abc import AsyncIterator
from hashlib import sha256

import pytest

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology import OntologyError
from harbor.ontology_contracts import (
    EndpointPair,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyDefinition,
)
from harbor.ontology_writes import Cause, add_links
from harbor.schemas import Evidence, Workspace, WorkspaceMeta
from harbor.store import save_workspace_with_ontology

pytestmark = pytest.mark.anyio
CAUSE = Cause("test", "setup", "test")
CONTENT = "Northwind shipped crates."
EVIDENCE = Evidence(
    id="E1",
    title="Manifest",
    kind="text",
    content=CONTENT,
    occurred_at="2024-01-01",
    sha256=sha256(CONTENT.encode()).hexdigest(),
)


def ships(cardinality: str) -> LinkType:
    return LinkType(
        id="ships",
        label="Ships",
        directional=True,
        cardinality=cardinality,
        source_label="ships",
        target_label="shipped by",
        allowed_pairs=[EndpointPair(source="organization", target="shipment")],
        properties=[
            PropertyDefinition(name="shipped_on", label="Shipped on", kind="date", nullable=True)
        ],
    )


@pytest.fixture
async def lab(settings: Settings, request: pytest.FixtureRequest) -> AsyncIterator[Database]:
    cardinality = getattr(request, "param", "one_to_many")
    database = Database(settings)
    objects = [
        ObjectRecord(id="O1", type_id="organization", name="Northwind"),
        ObjectRecord(id="O2", type_id="organization", name="Acme"),
        ObjectRecord(id="S1", type_id="shipment", name="HL-1"),
        ObjectRecord(id="S2", type_id="shipment", name="HL-2"),
    ]
    snapshot = OntologySnapshot(
        object_types=[
            ObjectType(id="organization", label="Organization", properties=[]),
            ObjectType(id="shipment", label="Shipment", properties=[]),
        ],
        link_types=[ships(cardinality)],
        objects=objects,
        assertions=[],
        links=[
            LinkRecord(
                id="L1",
                type_id="ships",
                source_id="O1",
                target_id="S1",
                evidence_ids=["E1"],
                properties={"shipped_on": "2024-03-01"},
            )
        ],
    )
    workspace = Workspace(
        meta=WorkspaceMeta(title="Ships", description="Synthetic"),
        evidence=[EVIDENCE],
        hypotheses=[],
        ontology=snapshot,
    )
    try:
        async with database.sessions.begin() as session:
            await save_workspace_with_ontology(session, workspace, CAUSE)
        yield database
    finally:
        await database.close()


def link(link_id: str, source: str, target: str, **properties: object) -> LinkRecord:
    return LinkRecord(
        id=link_id,
        type_id="ships",
        source_id=source,
        target_id=target,
        evidence_ids=["E1"],
        properties=properties,
    )


async def add(database: Database, *links: LinkRecord) -> None:
    async with database.sessions.begin() as session:
        await add_links(session, list(links), CAUSE)


async def test_link_property_of_the_wrong_kind_is_refused(lab: Database) -> None:
    with pytest.raises(OntologyError, match="Property requires date"):
        await add(lab, link("L2", "O1", "S2", shipped_on="March"))
    with pytest.raises(OntologyError, match="Unknown property: weight"):
        await add(lab, link("L2", "O1", "S2", weight=3))
    await add(lab, link("L2", "O1", "S2", shipped_on="2024-04-01"))


async def test_one_to_many_allows_one_source_per_target(lab: Database) -> None:
    with pytest.raises(OntologyError, match="This link type allows one source per target"):
        await add(lab, link("L2", "O2", "S1"))
    with pytest.raises(OntologyError, match="This link type allows one source per target"):
        await add(lab, link("L2", "O1", "S2"), link("L3", "O2", "S2"))
    await add(lab, link("L2", "O1", "S2"))


@pytest.mark.parametrize("lab", ["many_to_one"], indirect=True)
async def test_many_to_one_allows_one_target_per_source(lab: Database) -> None:
    with pytest.raises(OntologyError, match="This link type allows one target per source"):
        await add(lab, link("L2", "O1", "S2"))
    await add(lab, link("L2", "O2", "S2"))


@pytest.mark.parametrize("lab", ["many_to_many"], indirect=True)
async def test_many_to_many_is_unaffected(lab: Database) -> None:
    await add(lab, link("L2", "O2", "S1"), link("L3", "O1", "S2"), link("L4", "O2", "S2"))
