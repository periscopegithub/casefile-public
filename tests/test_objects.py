from datetime import date, timedelta
from hashlib import sha256
from typing import Final
from uuid import uuid4

import httpx
import pytest

from harbor.auth import Identity, require_member
from harbor.config import Settings
from harbor.database import Database
from harbor.evidence_files import write_evidence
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
from harbor.schemas import Evidence, Hypothesis
from harbor.store import (
    append_audit,
    audit,
    load_workspace,
    put_evidence,
    save_workspace,
    save_workspace_with_ontology,
)

pytestmark = pytest.mark.anyio

# The synthetic Harbor Ledger scenario that the removed seed job loaded.
KEY_RECORDS: Final = (
    (
        "Shipment manifest HL-104",
        "2025-01-14",
        ("O001", "O002", "S001"),
        "Aster Harbor Logistics shipped consignment HL-104 to Bellwether Imports. "
        "The signed manifest lists 120 crates of machine components. Clerk Mira Vale signed it.",
    ),
    (
        "Warehouse receiving register",
        "2025-01-15",
        ("O002", "S001", "P002"),
        "Bellwether receiving clerk Leon Fen recorded 92 crates for HL-104. "
        "The remaining 28 crates are not accounted for in this register. "
        "A later delivery is possible.",
    ),
    (
        "Aster account transfer",
        "2025-01-17",
        ("O001", "O003", "A001"),
        "Aster Harbor Logistics paid Cinder Advisory 48000 fictional credits. "
        "Reference: consulting Q1. "
        "This payment alone does not establish wrongdoing.",
    ),
    (
        "Consulting engagement letter",
        "2025-01-05",
        ("O001", "O003"),
        "Cinder Advisory contracted to provide a compliance review for 48000 credits. "
        "The letter is signed, but this collection contains no completed review report.",
    ),
    (
        "Warehouse witness account",
        "2025-02-02",
        ("P003", "P004", "O002"),
        "Witness Tessa Wren said a person called Rowan attended the warehouse on January 15. "
        "She did not know the surname and described poor lighting. Identification is uncertain.",
    ),
    (
        "Rowan Vale attendance record",
        "2025-01-15",
        ("P004", "O004"),
        "Independent attendance records place Rowan Vale at Dovetail Clinic from 08:00 to 18:00. "
        "This contradicts identification of Rowan Vale at the warehouse at 14:00 that day.",
    ),
    (
        "Contract driver roster",
        "2025-01-15",
        ("P005", "O002"),
        "Bellwether's driver roster lists Rowan Reed for the 14:00 receiving shift. "
        "Rowan Reed and Rowan Vale have different employee IDs and must remain distinct people.",
    ),
    (
        "Revised manifest HL-104",
        "2025-02-03",
        ("O001", "S001", "P001"),
        "Mira Vale submitted revision 2 of HL-104 listing 92 crates. "
        "Revision 1 listed 120. The revision was made 19 days after the receiving entry.",
    ),
    (
        "Manifest correction email",
        "2025-02-04",
        ("P001", "P006", "O001"),
        "Mira Vale told analyst Ivo Lane the original manifest contained a transcription error. "
        "The email requests checking the scale logs; it does not prove intentional falsification.",
    ),
    (
        "Scale maintenance notice",
        "2025-01-13",
        ("O005", "O002"),
        "Elm Measurement reported the warehouse scale was under maintenance January 13-16. "
        "No reliable scale record exists in this collection for HL-104.",
    ),
    (
        "Cinder ownership filing",
        "2025-02-10",
        ("O003", "P007"),
        "Cinder Advisory's ownership filing names Sera Moss as its controlling shareholder. "
        "The filing does not identify the beneficial owner of its recipient account.",
    ),
    (
        "Bellwether board minutes",
        "2025-02-11",
        ("O002", "P007"),
        "Sera Moss served as Bellwether's procurement adviser. "
        "The minutes declare a consulting relationship with Cinder, "
        "but record no approval of HL-104.",
    ),
    (
        "Shipment HL-208 receiving record",
        "2025-03-12",
        ("O001", "O002", "S002"),
        "HL-208 manifest lists 80 crates. Receiving lists 80 crates. "
        "This shipment does not exhibit the HL-104 quantity discrepancy.",
    ),
    (
        "Cinder second transfer",
        "2025-03-14",
        ("O001", "O003", "A001"),
        "Aster paid Cinder 32000 credits with reference consulting Q2. "
        "Together with the January 17 payment, "
        "the two recorded consulting transfers total 80000 credits.",
    ),
    (
        "Communications metadata extract",
        "2025-04-02",
        ("P001", "P007"),
        "Mira Vale and Sera Moss exchanged five business messages between March 10 and March 14. "
        "The message contents are absent. Contact frequency cannot establish criminal agreement.",
    ),
    (
        "Correction review memorandum",
        "2025-05-08",
        ("P006", "O001"),
        "Ivo Lane identified late corrections on HL-104 and two unrelated manifests. "
        "Some corrections concern addresses rather than quantities. "
        "A wider process problem is possible.",
    ),
    (
        "Witness clarification",
        "2025-05-20",
        ("P003", "P004", "P005"),
        "Tessa Wren withdrew her identification of Rowan Vale after reviewing the driver roster. "
        "She could not reliably identify either Rowan from her original observation.",
    ),
    (
        "Case completeness inventory",
        "2025-06-30",
        ("O001", "O003"),
        "Missing: consulting deliverables, original dispatch tally, complete correspondence, "
        "and account beneficial-owner confirmation. Current evidence does not establish guilt.",
    ),
)

PERSON_NAMES: Final = (
    "Mira Vale, Leon Fen, Tessa Wren, Rowan Vale, Rowan Reed, Ivo Lane, Sera Moss, Neri Ash, "
    "Oren Pike, Lina Dune, Cato Bell, Esme Tide, Dara Pine, Arlo Cove, Vera Flint, Bryn Lake, "
    "Nola Gray, Eden Marsh, Kira Dell, Tavi North, Sage Penn, Eli West, Remi Stone, Ada Finch, "
    "Noel Reed, Wren Sol, Luca Fern, Milo Crest, Iris Dawn, Zara Hill, Theo Moss, Lena Frost, "
    "Otto Rain, Maya Vale, Finn Grove, Rhea Elm, Axel Brook, Cleo Wave, Demi Field, Juno Oak"
).split(", ")
ORGANIZATION_NAMES: Final = (
    "Aster Harbor Logistics, Bellwether Imports, Cinder Advisory, Dovetail Clinic, "
    "Elm Measurement, Fable Freight, Grove Manufacturing, Hearth Parts, Indigo Retail, "
    "Juniper Services, Kestrel Supply, Lumen Storage, Morrow Transport, Northstar Tools, "
    "Orchard Trading"
).split(", ")
KINDS: Final = ("account", "organization", "person", "shipment")
SHIPMENT_FIGURES: Final = (
    ("E001", "declared_crates", 120, "The signed manifest lists 120 crates of machine components."),
    ("E008", "declared_crates", 92, "Mira Vale submitted revision 2 of HL-104 listing 92 crates."),
    (
        "E002",
        "received_crates",
        92,
        "Bellwether receiving clerk Leon Fen recorded 92 crates for HL-104.",
    ),
)
HYPOTHESES: Final = [
    Hypothesis(
        id="H001",
        title="Coordinated document manipulation",
        statement="Late manifest changes and related-party consulting may be linked.",
        supporting=["E001", "E002", "E003", "E008", "E011", "E012"],
        contradicting=["E004", "E009", "E010", "E013", "E016"],
    ),
    Hypothesis(
        id="H002",
        title="Administrative error and legitimate consulting",
        statement="Process weaknesses may explain corrections; payments may be legitimate.",
        supporting=["E004", "E009", "E010", "E013", "E016"],
        contradicting=["E002", "E008", "E018"],
    ),
    Hypothesis(
        id="H003",
        title="Witness identification is unreliable",
        statement="The warehouse witness cannot establish Rowan Vale's presence.",
        supporting=["E005", "E006", "E007", "E017"],
        contradicting=[],
    ),
]


def scenario_evidence() -> list[Evidence]:
    records = list(KEY_RECORDS)
    for i in range(162):
        day = (date(2025, 1, 1) + timedelta(days=i)).isoformat()
        person = i % 40 + 1
        organization = i % 15 + 1
        records.append(
            (
                f"Routine dispatch journal {i + 1:03}",
                day,
                (f"P{person:03}", f"O{organization:03}"),
                f"{PERSON_NAMES[person - 1]} recorded routine dispatch J-{i + 1:03} for "
                f"{ORGANIZATION_NAMES[organization - 1]} on {day}. "
                f"Declared and received units both equal {10 + i % 30}. "
                "This record supplies business context and does not imply a criminal association.",
            )
        )
    evidence = []
    for i, (title, day, ids, content) in enumerate(records, 1):
        body = f"SYNTHETIC TRAINING MATERIAL - NOT REAL EVIDENCE\n{title}\n{day}\n{content}"
        evidence.append(
            Evidence(
                id=f"E{i:03}",
                title=title,
                kind=("text", "csv", "pdf")[i % 3],
                content=body,
                occurred_at=day,
                entity_ids=list(ids),
                sha256=sha256(body.encode()).hexdigest(),
                locator="lines 1-4",
            )
        )
    return evidence


def cite(source: Evidence, quote: str) -> SourceReference:
    return SourceReference(
        evidence_id=source.id,
        version=source.version,
        sha256=source.sha256,
        locator=source.locator,
        quote=quote,
    )


def scenario_ontology(evidence: list[Evidence]) -> OntologySnapshot:
    text = [
        PropertyDefinition(name="name", label="Name", kind="text"),
        PropertyDefinition(name="description", label="Description", kind="text"),
    ]
    crates = [
        PropertyDefinition(name="declared_crates", label="Declared crates", kind="integer"),
        PropertyDefinition(name="received_crates", label="Received crates", kind="integer"),
    ]
    objects = [
        *(
            ObjectRecord(id=f"P{i:03}", type_id="person", name=name)
            for i, name in enumerate(PERSON_NAMES, 1)
        ),
        *(
            ObjectRecord(id=f"O{i:03}", type_id="organization", name=name)
            for i, name in enumerate(ORGANIZATION_NAMES, 1)
        ),
        ObjectRecord(id="A001", type_id="account", name="Aster operating account"),
        ObjectRecord(id="S001", type_id="shipment", name="Shipment HL-104"),
        ObjectRecord(id="S002", type_id="shipment", name="Shipment HL-208"),
    ]
    sources = {item.id: item for item in evidence}
    return OntologySnapshot(
        object_types=[
            ObjectType(
                id=kind,
                label=kind.title(),
                properties=[*text, *(crates if kind == "shipment" else [])],
            )
            for kind in KINDS
        ],
        link_types=[
            LinkType(
                id="co_mention",
                label="Co-mentioned in source",
                allowed_pairs=[EndpointPair(source=s, target=t) for s in KINDS for t in KINDS],
            )
        ],
        objects=objects,
        assertions=[
            *(
                PropertyAssertion(
                    id=f"{obj.id}:name:{item.id}",
                    object_id=obj.id,
                    property_name="name",
                    value=obj.name,
                    source=cite(item, obj.name),
                )
                for obj in objects
                for item in evidence
                if obj.id in item.entity_ids and obj.name in item.content
            ),
            *(
                PropertyAssertion(
                    id=f"S001:{name}:{evidence_id}",
                    object_id="S001",
                    property_name=name,
                    value=value,
                    source=cite(sources[evidence_id], quote),
                )
                for evidence_id, name, value, quote in SHIPMENT_FIGURES
            ),
        ],
        links=[
            LinkRecord(
                id=f"L{item.id[1:]}-{j}",
                type_id="co_mention",
                source_id=item.entity_ids[0],
                target_id=target,
                evidence_ids=[item.id],
            )
            for item in evidence
            for j, target in enumerate(item.entity_ids[1:], 1)
        ],
    )


async def seed(client: httpx.AsyncClient, settings: Settings) -> None:
    """Load the Harbor Ledger scenario into an empty workspace as the client's user, an editor."""
    signed_in = await client.get("/api/session")
    assert signed_in.status_code == 200, signed_in.text
    actor = signed_in.json()["user"]["staff_id"]
    seed_id = str(uuid4())
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await require_member(session, Identity(id=actor))
            current = await load_workspace(session, locked=True, ontology=False)
            evidence = [
                item.model_copy(update={"file_sha256": write_evidence(settings.data_dir, item)})
                for item in scenario_evidence()
            ]
            workspace = append_audit(current, audit(actor, "job.seed.completed", seed_id))
            # As the removed seed job did: a workspace that holds evidence only gains the audit
            # event, and the evidence rows go in first, so the change set names no evidence.
            if current.evidence:
                await save_workspace(session, workspace)
                return
            for item in evidence:
                await put_evidence(session, item)
            workspace = workspace.model_copy(
                update={
                    "evidence": evidence,
                    "hypotheses": list(HYPOTHESES),
                    "ontology": scenario_ontology(evidence),
                }
            )
            await save_workspace_with_ontology(session, workspace, Cause(actor, "seed", seed_id))
    finally:
        await database.close()


async def test_objects_are_typed_and_paginated(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    response = await client.get("/api/objects?kind=shipment&limit=1")
    assert response.status_code == 200
    page = response.json()
    assert page["total"] == 2
    assert len(page["items"]) == 1
    assert page["items"][0]["type_id"] == "shipment"


async def test_property_assertions_preserve_competing_sources(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    response = await client.get("/api/objects/S001")
    assert response.status_code == 200
    assertions = response.json()["assertions"]
    declared = [a for a in assertions if a["property_name"] == "declared_crates"]
    assert {(a["value"], a["source"]["evidence_id"]) for a in declared} == {
        (120, "E001"),
        (92, "E008"),
    }
    assert all(a["state"] == "source_assertion" for a in declared)
    assert all(a["source"]["version"] == 1 and a["source"]["sha256"] for a in declared)


async def test_invalid_property_value_is_rejected(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    response = await client.post(
        "/api/objects/validate",
        json={
            "id": "draft",
            "type_id": "shipment",
            "name": "Draft shipment",
            "properties": {"declared_crates": "not a number"},
        },
    )
    assert response.status_code == 422


async def test_link_endpoint_outside_the_graph_is_rejected(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    await seed(client, settings)
    response = await client.post(
        "/api/links/validate",
        json={
            "id": "draft",
            "type_id": "co_mention",
            "source_id": "S001",
            "target_id": "foreign-object",
            "evidence_ids": ["E001"],
        },
    )
    assert response.status_code == 422


async def test_object_routes_refuse_anonymous_users(client: httpx.AsyncClient) -> None:
    # Given requests that carry no token
    anonymous = {"Authorization": ""}

    # When they read the object and ontology routes
    statuses = {
        suffix: (await client.get(f"/api/{suffix}", headers=anonymous)).status_code
        for suffix in ("objects", "objects/S001", "ontology")
    }

    # Then every route asks the caller to sign in
    assert statuses == {"objects": 401, "objects/S001": 401, "ontology": 401}
