from uuid import uuid4

import httpx
import org_fixture
import pytest
from sqlalchemy import text
from test_import_api import approved as approved
from test_import_api import jade as jade

from harbor.config import Settings
from harbor.database import Database
from harbor.import_contracts import ImportBatch
from harbor.ontograph_seed import build_seed
from harbor.ontograph_seed_schema import LINK_PROPERTIES, SeedMappingError, adopt_existing_types
from harbor.ontograph_seed_source import bundled_snapshot
from harbor.ontology_contracts import (
    EndpointPair,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyDefinition,
)
from harbor.schemas import Workspace, WorkspaceMeta

pytestmark = pytest.mark.anyio
API = "/api"


def decision(batch: ImportBatch) -> dict:
    return {
        "expected_version": batch.expected_version,
        "source_sha256": batch.source_sha256,
        "acknowledged": True,
    }


async def test_reimport_maps_onto_the_latest_type_version(
    client: httpx.AsyncClient, approved: ImportBatch, settings: Settings
) -> None:
    rolled = await client.post(
        f"{API}/imports/{approved.id}/rollback",
        json=decision(approved),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert rolled.status_code == 200, rolled.text
    registry = (await client.get(f"{API}/types")).json()
    person = next(e for e in registry["object_types"] if e["id"] == "person")["definition"]
    version = (await client.get(f"{API}/workspace")).json()["meta"]["version"]
    nickname = {"name": "nickname", "label": "Nickname", "kind": "text", "nullable": True}
    proposed = await client.post(
        f"{API}/proposals",
        json={
            "title": "Nicknames",
            "action": "change_type",
            "idempotency_key": str(uuid4()),
            "expected_version": version,
            "evidence_ids": [],
            "type_change": {
                "subject": "object_type",
                "type_kind": "object",
                "type_id": "person",
                "base_version": 1,
                "reason": "Track nicknames",
                "definition": {
                    **person,
                    "version": 2,
                    "properties": [*person["properties"], nickname],
                },
            },
        },
    )
    assert proposed.status_code == 200, proposed.text
    assert (
        await client.post(
            f"{API}/proposals/{proposed.json()['id']}/review",
            json={"decision": "approved"},
            headers=org_fixture.APPROVER_HEADERS,
        )
    ).status_code == 200
    preview = await client.post(f"{API}/imports/preview")
    batch = ImportBatch.model_validate(preview.json())
    assert batch.status == "ready", batch.errors
    response = await client.post(
        f"{API}/imports/{batch.id}/approve",
        json=decision(batch),
        headers=org_fixture.APPROVER_HEADERS,
    )
    assert response.status_code == 200, response.text
    database = Database(settings)
    try:
        async with database.sessions() as session:
            rows = await session.execute(
                text("SELECT DISTINCT type_version FROM ontology_objects WHERE type_id = 'person'")
            )
            assert [r[0] for r in rows] == [2]
    finally:
        await database.close()


def workspace(*types: ObjectType, objects: list[ObjectRecord]) -> Workspace:
    return Workspace(
        meta=WorkspaceMeta(title="J", description="d"),
        evidence=[],
        hypotheses=[],
        ontology=OntologySnapshot(
            object_types=list(types), link_types=[], objects=objects, assertions=[], links=[]
        ),
    )


def test_unknown_or_rekinded_properties_are_refused() -> None:
    stored = ObjectType(
        id="person",
        version=2,
        label="Person",
        properties=[PropertyDefinition(name="age", label="Age", kind="integer")],
    )
    existing = OntologySnapshot(
        object_types=[stored.model_copy(update={"version": 1}), stored],
        link_types=[],
        objects=[],
        assertions=[],
        links=[],
    )
    record = ObjectRecord(id="P1", type_id="person", name="Ada", properties={"age": 3})
    fits = ObjectType(id="person", label="Person", properties=stored.properties)
    adopted = adopt_existing_types(workspace(fits, objects=[record]), existing)
    assert adopted.ontology is not None
    assert [t.version for t in adopted.ontology.object_types] == [1, 2]
    assert adopted.ontology.objects[0].type_version == 2
    extra = ObjectType(
        id="person",
        label="Person",
        properties=[*stored.properties, PropertyDefinition(name="shoe", label="Shoe", kind="text")],
    )
    with pytest.raises(SeedMappingError, match="person.shoe"):
        adopt_existing_types(workspace(extra, objects=[record]), existing)
    rekinded = ObjectType(
        id="person",
        label="Person",
        properties=[PropertyDefinition(name="age", label="Age", kind="text")],
    )
    with pytest.raises(SeedMappingError, match="person.age"):
        adopt_existing_types(workspace(rekinded, objects=[record]), existing)


def called(version: int, properties: list[PropertyDefinition]) -> OntologySnapshot:
    stored = LinkType(
        id="called",
        version=version,
        label="CALLED",
        directional=True,
        allowed_pairs=[EndpointPair(source="phone", target="phone")],
        properties=properties,
    )
    return OntologySnapshot(
        object_types=[], link_types=[stored], objects=[], assertions=[], links=[]
    )


DURATION_AS_INTEGER = [
    p.model_copy(update={"kind": "integer"}) if p.name == "duration" else p for p in LINK_PROPERTIES
]


@pytest.mark.parametrize(
    ("existing", "refusal"),
    [
        (called(1, []), "Imported property is not in the existing type: called.duration"),
        (
            called(1, DURATION_AS_INTEGER),
            "Imported property kind differs from the existing type: called.duration",
        ),
        (called(2, list(LINK_PROPERTIES)), None),
    ],
    ids=["missing", "rekinded", "fits"],
)
def test_an_existing_link_type_is_checked_like_an_object_type(
    existing: OntologySnapshot, refusal: str | None
) -> None:
    # Given the seed and a stored CALLED link type
    seed = build_seed(bundled_snapshot()).workspace

    # When the seed adopts the stored types
    if refusal is not None:
        # Then a missing or rekinded link property is refused, naming it
        with pytest.raises(SeedMappingError, match=refusal):
            adopt_existing_types(seed, existing)
        return
    adopted = adopt_existing_types(seed, existing)

    # Then a fitting stored version is kept, and every CALLED link uses it
    assert adopted.ontology is not None
    assert [t for t in adopted.ontology.link_types if t.id == "called"] == existing.link_types
    links = [link for link in adopted.ontology.links if link.type_id == "called"]
    assert len(links) == 15
    assert {link.type_version for link in links} == {2}
