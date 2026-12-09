from collections.abc import Mapping
from hashlib import sha256
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest

from harbor import org_store
from harbor.config import Settings
from harbor.database import Database
from harbor.evidence_files import write_payload
from harbor.ontology_contracts import (
    EndpointPair,
    LinkRecord,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyAssertion,
    PropertyDefinition,
    SourceReference,
)
from harbor.ontology_writes import Cause
from harbor.schemas import Evidence
from harbor.store import load_workspace, save_workspace_with_ontology

BASE = "/api"
CONTENT = (
    "Manifest: HL-1 received 92 crates; HL-2 received 140 crates; Northwind shipped both. "
    "A recount of HL-2 found 90 crates."
)
EVIDENCE = Evidence(
    id="E1",
    title="Manifest",
    kind="text",
    content=CONTENT,
    occurred_at="2024-01-01",
    sha256=sha256(CONTENT.encode()).hexdigest(),
    file_sha256=sha256(CONTENT.encode()).hexdigest(),
)
SHIPMENT = ObjectType(
    id="shipment",
    label="Shipment",
    properties=[
        PropertyDefinition(name="name", label="Name", kind="text"),
        PropertyDefinition(name="description", label="Description", kind="text"),
        PropertyDefinition(name="declared_crates", label="Declared crates", kind="integer"),
        PropertyDefinition(name="received_crates", label="Received crates", kind="integer"),
    ],
)
ORGANIZATION = ObjectType(
    id="organization",
    label="Organization",
    properties=[PropertyDefinition(name="code", label="Code", kind="integer", nullable=True)],
)
PERSON = ObjectType(
    id="person",
    label="Person",
    properties=[PropertyDefinition(name="country", label="Country", kind="text", nullable=True)],
)
EMPLOYED = LinkType(
    id="employed",
    label="Employed by",
    directional=True,
    allowed_pairs=[EndpointPair(source="person", target="organization")],
)
INFORMANT_CONTENT = "Informant: HL-4 received 150 crates at night."
SECRET_SOURCE: Final = "seed-secret"  # noqa: S105 -- a data source id, not a password
SECRET = Evidence(
    id="E2",
    title="Informant",
    kind="text",
    content=INFORMANT_CONTENT,
    occurred_at="2024-02-01",
    sha256=sha256(INFORMANT_CONTENT.encode()).hexdigest(),
    file_sha256=sha256(INFORMANT_CONTENT.encode()).hexdigest(),
)
CRATE_COUNT: dict[str, Any] = {
    "id": "crate_count",
    "version": 1,
    "label": "Crate count",
    "base": "integer",
    "minimum": 0,
    "maximum": 100,
    "unit": "crates",
}
INCOTERM: dict[str, Any] = {
    "id": "incoterm",
    "version": 1,
    "label": "Incoterm",
    "base": "text",
    "enum_values": ["FOB", "CIF"],
}


def quote(text: str) -> SourceReference:
    return SourceReference(
        evidence_id="E1", version=1, sha256=EVIDENCE.sha256, locator=EVIDENCE.locator, quote=text
    )


ASSERTIONS = [
    PropertyAssertion(
        id="S2:received:140",
        object_id="S2",
        property_name="received_crates",
        value=140,
        source=quote("HL-2 received 140 crates"),
    ),
    PropertyAssertion(
        id="S2:received:90",
        object_id="S2",
        property_name="received_crates",
        value=90,
        source=quote("A recount of HL-2 found 90 crates"),
    ),
]


def shipments() -> list[ObjectRecord]:
    return [
        ObjectRecord(id="S1", type_id="shipment", name="HL-1", properties={"received_crates": 92}),
        ObjectRecord(id="S2", type_id="shipment", name="HL-2", properties={"received_crates": 140}),
        ObjectRecord(id="S3", type_id="shipment", name="HL-3"),
    ]


@pytest.fixture
async def shipping(settings: Settings) -> None:
    database = Database(settings)
    snapshot = OntologySnapshot(
        object_types=[SHIPMENT, ORGANIZATION, PERSON],
        link_types=[EMPLOYED],
        objects=[
            *shipments(),
            ObjectRecord(id="O1", type_id="organization", name="Northwind"),
            ObjectRecord(id="P1", type_id="person", name="Ada", properties={"country": "GB"}),
        ],
        assertions=ASSERTIONS,
        links=[
            LinkRecord(
                id="L1", type_id="employed", source_id="P1", target_id="O1", evidence_ids=["E1"]
            )
        ],
    )
    write_payload(settings.data_dir, CONTENT.encode())
    try:
        async with database.sessions.begin() as session:
            current = await load_workspace(session, locked=True, ontology=False)
            workspace = current.model_copy(update={"evidence": [EVIDENCE], "ontology": snapshot})
            await save_workspace_with_ontology(session, workspace, Cause("test", "setup", "test"))
            for user_id, role in [
                ("local-developer", "reviewer"),
                ("investigator", "investigator"),
                ("viewer", "viewer"),
                ("second-reviewer", "reviewer"),
                (org_fixture.APPROVER, "approver"),
            ]:
                await org_fixture.add_member(session, user_id, role)
    finally:
        await database.close()


def definition(base: ObjectType | LinkType | None = None, **update: Any) -> dict[str, Any]:
    source = (base or SHIPMENT).model_dump(mode="json")
    source["version"] = source["version"] + 1
    return {**source, **update}


def with_property(index: int, **update: Any) -> list[dict[str, Any]]:
    properties = SHIPMENT.model_dump(mode="json")["properties"]
    properties[index] = {**properties[index], **update}
    return properties


async def hide_secret_shipment(settings: Settings) -> None:
    """Add HL-4 (150 crates), cited only by E2; both are in a source only the root Team reads."""
    from harbor.ontology_writes import create_objects
    from harbor.store import load_workspace, save_workspace

    write_payload(settings.data_dir, INFORMANT_CONTENT.encode())
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.register_source(session, "Secret", readers=(org_store.ROOT.id,))
            workspace = await load_workspace(session, locked=True)
            secret = SECRET.model_copy(update={"data_source_id": SECRET_SOURCE})
            await save_workspace(
                session, workspace.model_copy(update={"evidence": [*workspace.evidence, secret]})
            )
            reference = SourceReference(
                evidence_id="E2",
                version=1,
                sha256=SECRET.sha256,
                locator=SECRET.locator,
                quote="HL-4 received 150 crates",
            )
            hidden = ObjectRecord(
                id="S4",
                type_id="shipment",
                name="HL-4",
                properties={"received_crates": 150},
                source=reference,
            )
            await create_objects(session, [hidden], Cause("test", "setup", "test", SECRET_SOURCE))
    finally:
        await database.close()


async def case_version(client: httpx.AsyncClient) -> int:
    response = await client.get(f"{BASE}/workspace")
    assert response.status_code == 200, response.text
    return int(response.json()["meta"]["version"])


async def propose_type_change(
    client: httpx.AsyncClient,
    *,
    type_id: str = "shipment",
    type_kind: str = "object",
    subject: str = "object_type",
    base_version: int = 1,
    after: dict[str, Any] | None = None,
    status: str | None = None,
    reason: str = "Track incoterms",
    key: str | None = None,
    expected_version: int | None = None,
) -> httpx.Response:
    if expected_version is None:
        expected_version = await case_version(client)
    return await client.post(
        f"{BASE}/proposals",
        json={
            "title": f"Change {type_id}",
            "action": "change_type",
            "idempotency_key": key or str(uuid4()),
            "expected_version": expected_version,
            "evidence_ids": [],
            "type_change": {
                "subject": subject,
                "type_kind": type_kind,
                "type_id": type_id,
                "base_version": base_version,
                "definition": after,
                "status": status,
                "reason": reason,
            },
        },
    )


async def review(
    client: httpx.AsyncClient,
    proposal_id: str,
    decision: str = "approved",
    *,
    headers: Mapping[str, str] | None = org_fixture.APPROVER_HEADERS,
) -> httpx.Response:
    """Decide as the helper approver; headers=None decides as the client's own user."""
    return await client.post(
        f"{BASE}/proposals/{proposal_id}/review", json={"decision": decision}, headers=headers
    )


async def approved(client: httpx.AsyncClient, **kwargs: Any) -> dict[str, Any]:
    response = await propose_type_change(client, **kwargs)
    assert response.status_code == 200, response.text
    result = await review(client, response.json()["id"])
    assert result.status_code == 200, result.text
    return result.json()
