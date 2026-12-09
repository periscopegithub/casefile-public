from collections.abc import Callable
from datetime import date
from typing import Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from seed_support import TAN, seeded
from source_canary_seed import CANARY, CANARY_SOURCE, CANARY_VALUE, register_canary

from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.ontograph_seed_source import ONTOGRAPH_SEED, SEED_SOURCE_IDS, bundled_snapshot
from harbor.ontology_contracts import PropertyAssertion
from harbor.ontology_writes import Cause, add_assertions
from harbor.source_policy import ALLOW_ALL, SourcePolicy, readable_for, visibility_for

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
ANA_SOURCES: Final = {"seed-cnb-surveillance", "seed-spf", "T0003"}


@pytest.fixture
async def seeded_org(settings: Settings, org: org_fixture.Org) -> org_fixture.Org:
    await seeded(settings)
    return org


async def policy_of(settings: Settings, staff_id: str) -> object:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return await visibility_for(session, Identity(id=staff_id))
    finally:
        await database.close()


async def readable_of(settings: Settings, staff_id: str) -> frozenset[str]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            return await readable_for(session, Identity(id=staff_id))
    finally:
        await database.close()


async def grant(settings: Settings, team_id: str, *sources: str) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for source in sources:
                await org_fixture.grant_source(session, team_id, source)
    finally:
        await database.close()


async def same_as_unknown(client: httpx.AsyncClient, hidden: str, unknown: str) -> None:
    first, second = await client.get(hidden), await client.get(unknown)
    assert first.status_code == 404, (hidden, first.text)
    assert (first.status_code, first.content) == (second.status_code, second.content)


def ok(response: httpx.Response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


async def test_cara_reads_the_whole_seed(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the D16 org, seeded
    cara = client_as("cara")

    # When cara lists the objects, and the people
    every = ok(await cara.get("/api/objects", params={"limit": 1}))
    people = ok(await cara.get("/api/objects", params={"limit": 1, "kind": "person"}))

    # Then she reads all of them
    assert await policy_of(settings, "cara") is ALLOW_ALL
    assert (every["total"], people["total"]) == (165, 40)


async def test_ana_sees_only_values_from_her_sources(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the D16 org, seeded
    ana = client_as("ana")

    # When ana lists the objects, and the people
    page = ok(await ana.get("/api/objects", params={"limit": 100}))
    people = ok(await ana.get("/api/objects", params={"limit": 100, "kind": "person"}))

    # Then she sees 71 objects and 21 people, each only through her three sources
    assert (page["total"], len(page["items"])) == (71, 71)
    assert people["total"] == 21
    for item in page["items"]:
        assert item["name_source_id"] in ANA_SOURCES, item["id"]
        assert set(item.get("property_sources", {}).values()) <= ANA_SOURCES, item["id"]
        detail = ok(await ana.get(f"/api/objects/{item['id']}"))
        assert {a["data_source_id"] for a in detail["assertions"]} <= ANA_SOURCES
        assert {link["data_source_id"] for link in detail["links"]} <= ANA_SOURCES
        description_source = detail["object"].get("description_source_id", "")
        assert description_source in ANA_SOURCES | {""}


async def test_a_seeded_object_ana_cannot_name_answers_like_an_unknown_id(
    seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given the first case, whose title only the export itself carries
    cara, ana = client_as("cara"), client_as("ana")
    case = ok(await cara.get("/api/objects", params={"limit": 1, "kind": "case_record"}))
    case_record_id = case["items"][0]["id"]
    assert case["items"][0]["name_source_id"] == ONTOGRAPH_SEED

    # When / Then ana's read of it answers exactly as an unknown id, and cara's succeeds
    await same_as_unknown(ana, f"/api/objects/{case_record_id}", f"/api/objects/{uuid4()}")
    ok(await cara.get(f"/api/objects/{case_record_id}"))


async def test_the_source_canary_finds_nothing_hidden_beside_the_seed(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given a canary nationality on Tan Wei Ming, readable only by the canary's readers
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await register_canary(session)
            await add_assertions(
                session,
                [
                    PropertyAssertion(
                        id=f"{CANARY}-nationality",
                        object_id=TAN,
                        property_name="nationality",
                        value=CANARY_VALUE,
                        data_source_id=CANARY_SOURCE,
                        source_date=date(2026, 1, 1),
                    )
                ],
                Cause("test", "test", "canary", CANARY_SOURCE),
            )
    finally:
        await database.close()
    ana, cara = client_as("ana"), client_as("cara")

    # When ana reads every family that could carry it
    paths = [
        "/api/workspace",
        "/api/objects?limit=100",
        f"/api/objects/{TAN}",
        f"/api/objects/{TAN}/history",
        "/api/ontology",
        "/api/changes",
        f"/api/search?q={CANARY}",
        "/api/brief",
    ]
    bodies = {path: await ana.get(path) for path in paths}

    # Then none carries the canary, while cara reads it as Tan's latest nationality
    for path, response in bodies.items():
        assert response.status_code == 200, (path, response.text)
        assert CANARY not in response.text, path
    tan = ok(await cara.get(f"/api/objects/{TAN}"))["object"]
    assert tan["properties"]["nationality"] == CANARY_VALUE
    assert tan["property_sources"]["nationality"] == CANARY_SOURCE


async def test_ontograph_seed_alone_reads_nothing_of_the_export(
    settings: Settings, seeded_org: org_fixture.Org, client_as: Clients
) -> None:
    # Given vic's Team granted the export's own source beside MAS Tip-off
    await grant(settings, "T0004", ONTOGRAPH_SEED)
    vic = client_as("vic")

    # When vic reads the workspace, the export's evidence, search and her objects
    readable = await readable_of(settings, "vic")
    workspace = ok(await vic.get("/api/workspace"))
    found = ok(await vic.get("/api/search", params={"q": "Tan Wei Ming"}))
    objects = ok(await vic.get("/api/objects", params={"limit": 100}))

    # Then the export's own source reads nothing without every seed source
    assert ONTOGRAPH_SEED not in readable
    assert isinstance(await policy_of(settings, "vic"), SourcePolicy)
    evidence_ids = {item["id"] for item in workspace["evidence"]}
    assert not {"JD-SNAPSHOT", f"JD-{TAN}"} & evidence_ids
    assert all(item.get("data_source_id") != ONTOGRAPH_SEED for item in workspace["evidence"])
    for hidden in ("JD-SNAPSHOT", f"JD-{TAN}"):
        await same_as_unknown(
            vic, f"/api/evidence/{hidden}/download", "/api/evidence/JD-unknown/download"
        )
    assert found == []
    for item in objects["items"]:
        assert item["name_source_id"] != ONTOGRAPH_SEED, item["id"]
        assert ONTOGRAPH_SEED not in item.get("property_sources", {}).values(), item["id"]

    # Given the other thirteen seed sources too
    await grant(settings, "T0004", *sorted(SEED_SOURCE_IDS - {ONTOGRAPH_SEED, "seed-mas-tip-off"}))

    # When vic downloads the snapshot
    download = await vic.get("/api/evidence/JD-SNAPSHOT/download")

    # Then she reads all fifteen and receives the export's bytes
    assert await readable_of(settings, "vic") >= SEED_SOURCE_IDS
    assert download.status_code == 200, download.text
    assert download.content == bundled_snapshot().raw_sql.encode()
