import json
from collections.abc import Callable
from datetime import date
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from qa_graph import load_qa_graph
from trigger_support import activate_trigger, save_trigger
from type_change_support import shipping as shipping

from harbor import org_store
from harbor.auth import Identity
from harbor.config import Settings
from harbor.database import Database
from harbor.ids import stable_id
from harbor.ontology_contracts import NAME_KEY, ObjectRecord, PropertyAssertion, SourceReference
from harbor.ontology_writes import (
    Cause,
    add_assertions,
    create_objects,
    delete_records,
    get_object,
    overwrite_object,
    pin_value,
)
from harbor.schemas import Evidence
from harbor.source_policy import ALLOW_ALL, visibility_for
from harbor.store import load_workspace
from harbor.trigger_engine import evaluate_triggers
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
READERS: Final = ("ana", "cara")
PEOPLE: Final = b"id,name\n001,Ada\n"
TWO_PEOPLE: Final = b"id,name\nQ-1,Ada\nQ-2,Bea\n"
SECRET_ROWS: Final = (
    b"id,name,nationality\nP-901,Zed Secretname,Ruritanian\nP-902,Yan Quietname,Ruritanian\n"
)
OTHER_ROWS: Final = b"id,name,nationality\nP-901,Zed Other,Freedonian\n"
VIC_ROWS: Final = b"id,name,nationality\nP-901,Zed Other,Freedonian\nP-903,Vic Own,Freedonian\n"
SECRET_WORDS: Final = ("Zed Secretname", "Yan Quietname", "Ruritanian", "P-902")
OTHER_WORDS: Final = ("Zed Other", "Freedonian")
ICA_WORDS: Final = (
    "Indonesian",
    "Thai",
    "Account 002",
    "seed-ica",
    '"ICA"',
    "O2",
    "A2",
    "L3",
    "L4",
    "L5",
    "E3",
)
NAME_FILTER: Final = "The object's name is not a property; search it with q"
QUOTE: Final = "works for Northwind Trading"
HIDDEN_NAME: Final = "Hidden Harbour Corp"
HISTORY_SURFACES: Final = (
    "/api/objects/P2/history",
    "/api/changes?before=head&limit=100",
    "/api/workspace",
    "/api/brief",
)
PROPOSAL_SURFACES: Final = (
    "/api/workspace",
    "/api/brief",
    "/api/action-types/create_object/log",
    "/api/changes?before=head&limit=100",
)
QUIET: Final = "secret description words"
QUIET_SURFACES: Final = (
    "/api/objects/Q9",
    "/api/objects?kind=organization",
    "/api/ontology",
    "/api/workspace",
    "/api/objects/Q9/history",
    "/api/changes?before=head&limit=100",
)
QUIET_CAUSE: Final = Cause("test", "setup", "quiet")
NATIONALITY_CAUSE: Final = Cause("local-developer", "proposal", "p-nationality")
ICA_QUOTE: Final = "Ben Tan works for Blue Line Shipping"
CNB_QUOTE: Final = "signed a partnership"
WATCH: Final[dict[str, Any]] = {
    "id": "nationality_watch",
    "label": "Nationality watch",
    "watch": {"kind": "base", "types": ["person"]},
    "condition": {"kind": "property_changed", "properties": ["nationality"]},
    "effect": {"action": "create_task", "title": "Recheck the nationality", "parameters": {}},
}
WATCHES: Final = (
    WATCH,
    {
        **WATCH,
        "id": "nationality_cited",
        "label": "Cited nationality watch",
        "effect": {
            **WATCH["effect"],
            "title": "Recheck the cited nationality",
            "cite_source": True,
        },
    },
)
LINEAGE_QUOTE: Final = "Blue Line Shipping owns account 002"
LINEAGE_SURFACES: Final = (
    "/api/workspace",
    "/api/brief",
    "/api/objects/O1",
    "/api/action-types/select_property_value/log",
    "/api/changes?before=head&limit=100",
)


@pytest.fixture
async def qa_fixture(settings: Settings, org: org_fixture.Org) -> None:
    await load_qa_graph(settings)


async def query(client: httpx.AsyncClient, **base: Any) -> httpx.Response:
    return await client.post("/api/object-sets/query", json={"set": {"kind": "base", **base}})


def found(response: httpx.Response) -> tuple[int, list[str]]:
    assert response.status_code == 200, response.text
    return response.json()["total"], [item["id"] for item in response.json()["items"]]


def ids(items: list[dict[str, Any]]) -> list[str]:
    return sorted(item["id"] for item in items)


async def same_404(client: httpx.AsyncClient, hidden: str, unknown: str, detail: str) -> None:
    first = await client.get(hidden)
    second = await client.get(unknown)
    assert (first.status_code, second.status_code) == (404, 404), (first.text, second.text)
    assert first.content == second.content
    assert first.json() == {"detail": detail}
    assert list(first.headers.keys()) == list(second.headers.keys())


async def proposed(
    client: httpx.AsyncClient, action: str, parameters: dict[str, str]
) -> dict[str, Any]:
    workspace = await client.get("/api/workspace")
    assert workspace.status_code == 200, workspace.text
    response = await client.post(
        "/api/proposals",
        json={
            "title": "Reviewed change",
            "action": action,
            "expected_version": workspace.json()["meta"]["version"],
            "evidence_ids": ["E1"],
            "quote": QUOTE,
            "idempotency_key": str(uuid4()),
            "parameters": parameters,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


async def approved(client: httpx.AsyncClient, proposal_id: str) -> None:
    response = await client.post(
        f"/api/proposals/{proposal_id}/review", json={"decision": "approved"}
    )
    assert response.status_code == 200, response.text


async def naming(client: httpx.AsyncClient, *words: str) -> list[tuple[str, str]]:
    answers = {path: await client.get(path) for path in PROPOSAL_SURFACES}
    for answer in answers.values():
        assert answer.status_code == 200, answer.text
    named = [HIDDEN_NAME, *words]
    return [
        (path, word) for path, answer in answers.items() for word in named if word in answer.text
    ]


async def upload(
    client: httpx.AsyncClient, dataset_id: str, content: bytes = PEOPLE
) -> httpx.Response:
    return await client.post(
        f"/api/datasets/{dataset_id}/uploads",
        params={"filename": "people.csv"},
        content=content,
        headers={"Content-Type": "text/csv"},
    )


def accepted(response: httpx.Response) -> Any:
    assert response.status_code in {200, 201, 202}, response.text
    return response.json()


async def people(developer: httpx.AsyncClient, properties: dict[str, str]) -> tuple[str, int]:
    dataset = accepted(
        await developer.post(
            "/api/datasets",
            json={
                "name": "People",
                "kind": "object",
                "type_id": "person",
                "request_id": str(uuid4()),
            },
        )
    )
    mapping = accepted(
        await developer.post(
            f"/api/datasets/{dataset['id']}/mappings",
            json={
                "source_id_field": "id",
                "display_name_field": "name",
                "properties": properties,
                "request_id": str(uuid4()),
            },
        )
    )
    return dataset["id"], mapping["version"]


async def preview_request(
    client: httpx.AsyncClient, upload_id: str, mapping_version: int
) -> dict[str, Any]:
    workspace = accepted(await client.get("/api/workspace"))
    return {
        "upload_id": upload_id,
        "mapping_version": mapping_version,
        "expected_version": workspace["meta"]["version"],
        "request_id": str(uuid4()),
    }


async def previewed(
    client: httpx.AsyncClient, settings: Settings, dataset_id: str, request: dict[str, Any]
) -> dict[str, Any]:
    queued = accepted(await client.post(f"/api/datasets/{dataset_id}/previews", json=request))
    await run_worker(settings, once=True)
    return accepted(await client.get(f"/api/datasets/{dataset_id}/revisions/{queued['id']}"))


async def approved_revision(
    developer: httpx.AsyncClient, revision: dict[str, Any]
) -> dict[str, Any]:
    return accepted(
        await developer.post(
            f"/api/datasets/{revision['dataset_id']}/revisions/{revision['id']}/approve",
            json={
                "source_sha256": revision["source_sha256"],
                "mapping_version": revision["mapping_version"],
                "preview_digest": revision["preview_digest"],
                "expected_version": revision["expected_version"],
                "request_id": str(uuid4()),
                "acknowledged": True,
            },
        )
    )


def unnamed(response: httpx.Response, words: tuple[str, ...]) -> list[str]:
    assert response.status_code in {200, 202}, response.text
    return [word for word in words if word in response.text]


async def what_she_sees(
    client: httpx.AsyncClient, dataset_id: str, upload_id: str, revision_id: str, evidence_id: str
) -> dict[str, tuple[int, bytes]]:
    paths = (
        f"/api/datasets/{dataset_id}/uploads",
        f"/api/datasets/{dataset_id}/uploads/{upload_id}/source",
        f"/api/datasets/{dataset_id}/revisions/{revision_id}",
        f"/api/evidence/{evidence_id}/download",
    )
    answers = {path: await client.get(path) for path in paths}
    return {path: (answer.status_code, answer.content) for path, answer in answers.items()}


async def quiet_corp(settings: Settings) -> None:
    """Q9, named and described by ICA, with an older SPF name and an SPF country citing E1."""
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            evidence = (await load_workspace(session, ontology=False)).evidence
            e1 = next(item for item in evidence if item.id == "E1")
            cited = SourceReference(
                evidence_id=e1.id,
                version=e1.version,
                sha256=e1.sha256,
                locator=e1.locator,
                quote="Northwind Trading",
            )
            values = [
                ("Q9-name-ica", NAME_KEY, "Quiet Secret Corp", "seed-ica", None, date(2026, 5, 1)),
                ("Q9-name-spf", NAME_KEY, "Quiet Public Name", "seed-spf", cited, date(2026, 1, 1)),
                ("Q9-country-spf", "country", "Singapore", "seed-spf", cited, date(2026, 1, 1)),
            ]
            record = ObjectRecord(
                id="Q9",
                type_id="organization",
                name="Quiet Secret Corp",
                description=QUIET,
                name_source_id="seed-ica",
            )
            candidates = [
                PropertyAssertion(
                    id=candidate_id,
                    object_id="Q9",
                    property_name=key,
                    value=value,
                    source=proof,
                    data_source_id=source,
                    source_date=dated,
                )
                for candidate_id, key, value, source, proof, dated in values
            ]
            await create_objects(session, [record], QUIET_CAUSE, candidates=candidates)
    finally:
        await database.close()


async def described_corp(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            evidence = (await load_workspace(session, ontology=False)).evidence
            e1 = next(item for item in evidence if item.id == "E1")
            name = PropertyAssertion(
                id="Q8-name-spf",
                object_id="Q8",
                property_name=NAME_KEY,
                value="Quiet Public Name",
                source=SourceReference(
                    evidence_id=e1.id,
                    version=e1.version,
                    sha256=e1.sha256,
                    locator=e1.locator,
                    quote="Northwind Trading",
                ),
                data_source_id="seed-spf",
                source_date=date(2026, 1, 1),
            )
            record = ObjectRecord(
                id="Q8",
                type_id="organization",
                name="Quiet Public Name",
                description=QUIET,
                name_source_id="seed-spf",
                description_source_id="seed-ica",
            )
            await create_objects(session, [record], QUIET_CAUSE, candidates=[name])
    finally:
        await database.close()


async def quiet_on(client: httpx.AsyncClient) -> list[str]:
    answers = {path: await client.get(path) for path in QUIET_SURFACES}
    for answer in answers.values():
        assert answer.status_code == 200, answer.text
    return [path for path, answer in answers.items() if QUIET in answer.text]


async def select_value(
    client: httpx.AsyncClient, object_id: str, assertion_id: str
) -> dict[str, Any]:
    workspace = accepted(await client.get("/api/workspace"))
    shown = accepted(await client.get(f"/api/objects/{object_id}"))
    response = await client.post(
        "/api/proposals",
        json={
            "title": "Show this value",
            "action": "select_property_value",
            "target_id": object_id,
            "expected_version": workspace["meta"]["version"],
            "evidence_ids": ["E1"],
            "idempotency_key": str(uuid4()),
            "property_selection": {
                "assertion_id": assertion_id,
                "expected_object_version": shown["object"]["version"],
                "reason": "Prefer the SPF record",
            },
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def citing(evidence: list[Evidence], evidence_id: str, quote: str) -> SourceReference:
    item = next(e for e in evidence if e.id == evidence_id)
    return SourceReference(
        evidence_id=item.id,
        version=item.version,
        sha256=item.sha256,
        locator=item.locator,
        quote=quote,
    )


async def revoked(settings: Settings, team_id: str, source_id: str) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.revoke_source(session, team_id, source_id)
    finally:
        await database.close()


async def nationalities(settings: Settings, *values: tuple[str, str, str, date, str, str]) -> None:
    """P2's nationality candidates (id, value, source, date, cited evidence, quote), one write."""
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            evidence = (await load_workspace(session, ontology=False)).evidence
            await add_assertions(
                session,
                [
                    PropertyAssertion(
                        id=candidate_id,
                        object_id="P2",
                        property_name="nationality",
                        value=value,
                        source=citing(evidence, evidence_id, quote),
                        data_source_id=source,
                        source_date=dated,
                    )
                    for candidate_id, value, source, dated, evidence_id, quote in values
                ],
                NATIONALITY_CAUSE,
            )
    finally:
        await database.close()


async def evaluated(settings: Settings) -> int:
    database = Database(settings)
    try:
        return await evaluate_triggers(database.sessions)
    finally:
        await database.close()


async def watching(
    author: httpx.AsyncClient, activator: httpx.AsyncClient, definition: dict[str, Any]
) -> None:
    saved = await save_trigger(author, definition, f"{definition['id']}-v1")
    assert saved.status_code == 201, saved.text
    activated = await activate_trigger(
        activator, definition["id"], 1, None, f"{definition['id']}-on", headers=None
    )
    assert activated.status_code == 200, activated.text


async def fired(client: httpx.AsyncClient) -> dict[str, list[dict[str, Any]]]:
    return {
        watch["id"]: accepted(await client.get(f"/api/triggers/{watch['id']}/firings"))
        for watch in WATCHES
    }


async def seen_by(client: httpx.AsyncClient) -> tuple[dict[str, list[str]], list[str], Any]:
    firings = {key: [f["id"] for f in found] for key, found in (await fired(client)).items()}
    proposals = accepted(await client.get("/api/workspace"))["proposals"]
    drafted = [p["id"] for p in proposals if p["title"].startswith("Recheck")]
    shown = accepted(await client.get("/api/objects/P2"))["object"]["properties"]
    return firings, drafted, shown.get("nationality")


async def derived_country(settings: Settings) -> None:
    """O1's SPF country citing E1, whose lineage joins a row that ICA's E3 holds."""
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            evidence = (await load_workspace(session, ontology=False)).evidence
            proof = citing(evidence, "E1", "Northwind Trading")
            lineage = {
                "label": "transformation-derived",
                "output_field": "country",
                "raw_source": proof.model_dump(mode="json"),
                "join": {
                    "raw_source": citing(evidence, "E3", LINEAGE_QUOTE).model_dump(mode="json")
                },
            }
            derived = PropertyAssertion(
                id="O1-country-derived",
                object_id="O1",
                property_name="country",
                value="Singapore",
                source=proof,
                metadata={"transformation": lineage},
                data_source_id="seed-spf",
            )
            await add_assertions(session, [derived], QUIET_CAUSE)
    finally:
        await database.close()


async def test_a_name_only_an_ica_candidate_holds_finds_nothing_for_ana(
    client_as: Clients, qa_fixture: None
) -> None:
    # Given Blue Line Shipping (O2), named only by ICA, which ana does not read
    # When ana and cara search for it by name in the object list and in an object set
    listed = {
        reader: await client_as(reader).get("/api/objects", params={"q": "Blue Line"})
        for reader in READERS
    }
    queried = {reader: await query(client_as(reader), q="Blue Line") for reader in READERS}

    # Then ana finds nothing on either surface, and cara finds O2
    for answers in (listed, queried):
        assert {reader: found(answer) for reader, answer in answers.items()} == {
            "ana": (0, []),
            "cara": (1, ["O2"]),
        }


async def test_filtering_on_an_ica_only_nationality_returns_nothing_for_ana(
    client_as: Clients, qa_fixture: None
) -> None:
    # Given P1 (SPF Singaporean, ICA Indonesian primary), P2 (CNB Malaysian) and P3 (ICA Thai)
    filters: dict[str, tuple[dict[str, Any], dict[str, list[str]]]] = {
        "equals Indonesian": (
            {"op": "equals", "value": "Indonesian"},
            {"ana": [], "cara": ["P1"]},
        ),
        "in Indonesian or Thai": (
            {"op": "in", "values": ["Indonesian", "Thai"]},
            {"ana": [], "cara": ["P1", "P3"]},
        ),
        "missing": ({"op": "missing"}, {"ana": ["P3"], "cara": []}),
        "equals Singaporean": (
            {"op": "equals", "value": "Singaporean"},
            {"ana": ["P1"], "cara": []},
        ),
    }
    for name, (condition, expected) in filters.items():
        # When each reader filters people on nationality
        answers = {
            reader: await query(
                client_as(reader),
                types=["person"],
                filters=[{"property": "nationality", **condition}],
            )
            for reader in READERS
        }

        # Then each matches the values they can read, and nothing else
        assert {reader: found(answer)[1] for reader, answer in answers.items()} == expected, name


async def test_totals_and_per_type_counts_count_only_objects_with_a_readable_name(
    client_as: Clients, qa_fixture: None
) -> None:
    # Given the QA graph, where O2 and A2 have only ICA names
    # When ana and cara query every object and list them
    queried = {reader: await query(client_as(reader)) for reader in READERS}
    listed = {reader: await client_as(reader).get("/api/objects") for reader in READERS}

    # Then totals and per-type counts leave out the objects ana cannot name
    assert {
        reader: (answer.json()["total"], answer.json()["counts"])
        for reader, answer in queried.items()
    } == {
        "ana": (5, {"account": 1, "organization": 1, "person": 3}),
        "cara": (7, {"account": 2, "organization": 2, "person": 3}),
    }
    assert {reader: found(answer)[0] for reader, answer in listed.items()} == {
        "ana": 5,
        "cara": 7,
    }

    # When ana pages through them two at a time
    pages: list[list[str]] = []
    cursor: str | None = None
    for _ in range(5):
        body: dict[str, Any] = {"set": {"kind": "base"}, "limit": 2}
        if cursor is not None:
            body["cursor"] = cursor
        page = await client_as("ana").post("/api/object-sets/query", json=body)
        pages.append(found(page)[1])
        cursor = page.json()["next_cursor"]
        if cursor is None:
            break

    # Then she sees each of her five objects once, in the order of the names she reads
    assert cursor is None
    assert pages == [["A1", "P1"], ["P2", "P3"], ["O1"]]


async def test_graph_degree_and_neighbour_counts_leave_out_hidden_links(
    client_as: Clients, qa_fixture: None
) -> None:
    # Given O1, linked to P1 (L1, SPF) and to O2 (L5, CNB Surveillance), whose name is ICA's
    # When ana and cara expand O1, and look for a path from O1 to P2
    expanded = {
        reader: await client_as(reader).post("/api/graph", json={"expand_id": "O1"})
        for reader in READERS
    }
    analysed = {
        reader: await client_as(reader).post(
            "/api/graph/analyze",
            json={"source_id": "O1", "target_id": "P2", "follow_direction": False},
        )
        for reader in READERS
    }
    for answer in (*expanded.values(), *analysed.values()):
        assert answer.status_code == 200, answer.text

    # Then ana's expansion leaves out the link to the object she cannot see
    assert {
        reader: (ids(answer.json()["objects"]), ids(answer.json()["links"]))
        for reader, answer in expanded.items()
    } == {
        "ana": (["O1", "P1"], ["L1"]),
        "cara": (["O1", "O2", "P1"], ["L1", "L5"]),
    }

    # And her analysis finds no path and no common neighbour through it
    assert {
        reader: (answer.json()["status"], answer.json()["common_ids"])
        for reader, answer in analysed.items()
    } == {"ana": ("no_path", []), "cara": ("found", ["O2"])}


async def test_evidence_search_leaves_out_unreadable_evidence(
    client_as: Clients, qa_fixture: None
) -> None:
    # Given E3 (ICA) and E4 (CNB Surveillance), which both mention Blue Line
    # When ana and cara search the evidence
    hits = {
        reader: await client_as(reader).get("/api/search", params={"q": "Blue Line"})
        for reader in READERS
    }
    for answer in hits.values():
        assert answer.status_code == 200, answer.text

    # Then ana's results leave out E3, and E4 names only the object she can see
    assert {reader: [item["id"] for item in answer.json()] for reader, answer in hits.items()} == {
        "ana": ["E4"],
        "cara": ["E3", "E4"],
    }
    assert hits["ana"].json()[0]["entity_ids"] == ["O1"]


async def test_hidden_and_unknown_ids_give_byte_identical_404s(
    client_as: Clients, qa_fixture: None
) -> None:
    ana = client_as("ana")

    # When ana asks for O2, its history and E3's original, and for ids that do not exist
    # Then each answer is the unknown id's, byte for byte
    await same_404(ana, "/api/objects/O2", "/api/objects/no-such-id", "Object not found")
    await same_404(
        ana, "/api/objects/O2/history", "/api/objects/no-such-id/history", "Object not found"
    )
    await same_404(
        ana,
        "/api/evidence/E3/download",
        "/api/evidence/no-such-id/download",
        "Evidence not found",
    )

    # When she reads O1, expands it and reads the ontology
    detail = await ana.get("/api/objects/O1")
    graph = await ana.post("/api/graph", json={"expand_id": "O1"})
    ontology = await ana.get("/api/ontology")
    for answer in (detail, graph, ontology):
        assert answer.status_code == 200, answer.text

    # Then L5, whose other end she cannot see, is on none of them
    assert ids(detail.json()["links"]) == ["L1"]
    assert ids(graph.json()["links"]) == ["L1"]
    assert ids(ontology.json()["links"]) == ["L1", "L2"]


async def test_vic_reads_nothing_of_the_fixture(client_as: Clients, qa_fixture: None) -> None:
    vic = client_as("vic")

    # When vic, who reads only MAS Tip-off, lists the objects
    listed = await vic.get("/api/objects")

    # Then there are none
    assert found(listed) == (0, [])

    # And P2 is as unknown to him as an id that does not exist
    await same_404(vic, "/api/objects/P2", "/api/objects/no-such-id", "Object not found")


async def test_no_ica_value_reaches_ana(client_as: Clients, qa_fixture: None) -> None:
    ana = client_as("ana")

    # When ana reads P1, the object list, the ontology, the workspace, a graph slice of P1, P2
    # and O1, and a comparison of P1 and P2
    answers = {
        "detail": await ana.get("/api/objects/P1"),
        "objects": await ana.get("/api/objects"),
        "ontology": await ana.get("/api/ontology"),
        "workspace": await ana.get("/api/workspace"),
        "graph": await ana.post("/api/graph", json={"node_ids": ["P1", "P2", "O1"]}),
        "compare": await ana.post("/api/objects/compare", json={"left_id": "P1", "right_id": "P2"}),
    }

    # Then every answer succeeds and none holds an ICA value, source, label or id
    assert {name: answer.status_code for name, answer in answers.items()} == dict.fromkeys(
        answers, 200
    )
    assert {
        name: [word for word in ICA_WORDS if word in answer.text]
        for name, answer in answers.items()
    } == dict.fromkeys(answers, [])

    # And cara, who reads ICA, does see them
    cara = await client_as("cara").get("/api/objects/P1")
    assert cara.status_code == 200, cara.text
    assert "Indonesian" in cara.text and "seed-ica" in cara.text


async def test_identical_bytes_from_a_team_that_cannot_read_the_first_upload_make_a_new_upload(
    client_as: Clients, qa_fixture: None
) -> None:
    developer, ana, vic = (client_as(reader) for reader in ("local-developer", "ana", "vic"))

    # Given an object dataset with a mapping
    created = await developer.post(
        "/api/datasets",
        json={"name": "People", "kind": "object", "type_id": "person", "request_id": str(uuid4())},
    )
    assert created.status_code == 201, created.text
    dataset_id = created.json()["id"]
    mapping = await developer.post(
        f"/api/datasets/{dataset_id}/mappings",
        json={
            "source_id_field": "id",
            "display_name_field": "name",
            "properties": {},
            "request_id": str(uuid4()),
        },
    )
    assert mapping.status_code == 201, mapping.text

    # When ana uploads the bytes, then vic, who cannot read her Team's source, uploads the same
    # bytes, and then ana uploads them again
    first = await upload(ana, dataset_id)
    assert first.status_code == 201, first.text
    second = await upload(vic, dataset_id)
    assert second.status_code == 201, second.text
    again = await upload(ana, dataset_id)
    assert again.status_code == 201, again.text

    # Then ana's upload comes from her Team
    mine = first.json()
    assert mine["data_source_id"] == "T0003"

    # And vic gets a new upload of his own Team that says nothing of hers
    theirs = second.json()
    assert theirs["id"] != mine["id"]
    assert (theirs["data_source_id"], theirs["created_by"]) == ("T0004", "vic")
    assert mine["id"] not in second.text
    assert "ana" not in second.text

    # And ana's second upload is her first one
    assert again.json() == mine

    # And each lists only the upload they can read
    listed = {
        reader: await client.get(f"/api/datasets/{dataset_id}/uploads")
        for reader, client in (("ana", ana), ("vic", vic))
    }
    for answer in listed.values():
        assert answer.status_code == 200, answer.text
    assert {
        reader: [item["id"] for item in answer.json()] for reader, answer in listed.items()
    } == {
        "ana": [mine["id"]],
        "vic": [theirs["id"]],
    }


async def test_a_retired_links_values_never_reach_a_reader_of_other_sources(
    client_as: Clients, qa_fixture: None
) -> None:
    cara, gil, ben = (client_as(name) for name in ("cara", "gil", "ben"))

    # Given cara's link from Ben Tan to Northwind Trading, which gil approves, so it comes from
    # cara's root Team's source, which ben's Team does not read
    linked = await proposed(
        cara, "create_link", {"link_type": "employed_by", "source": "P2", "target": "O1"}
    )
    await approved(gil, linked["id"])
    link_id = linked["changes"]["links"][0]["id"]
    while_stored = await ben.get("/api/objects/P2/history")
    assert while_stored.status_code == 200, while_stored.text

    # When cara retires it and gil approves, so no stored value comes from that source any more
    retired = await proposed(cara, "retire_link", {"link": link_id, "reason": "Wrong person"})
    await approved(gil, retired["id"])

    # Then Ben Tan's history, the change feed, the workspace and the brief never name the link
    # for ben, before or after it was retired
    answers = {path: await ben.get(path) for path in HISTORY_SURFACES}
    assert {path: answer.status_code for path, answer in answers.items()} == dict.fromkeys(
        answers, 200
    )
    assert [path for path, answer in answers.items() if link_id in answer.text] == []
    assert link_id not in while_stored.text

    # And cara, who reads the root Team's source, sees the link created and deleted
    history = await client_as("cara").get("/api/objects/P2/history")
    assert history.status_code == 200, history.text
    assert {
        (version["record_id"], version["operation"])
        for version in history.json()
        if version["kind"] == "link"
    } >= {(link_id, "created"), (link_id, "deleted")}


async def test_an_approved_object_a_reader_cannot_see_leaves_no_trace_in_her_workspace(
    settings: Settings, client_as: Clients, qa_fixture: None
) -> None:
    ana, ben, cara = (client_as(name) for name in ("ana", "ben", "cara"))

    # Given ben's proposal of an organization, citing SPF's E1, which ana reads too
    proposal = await proposed(
        ben, "create_object", {"object_type": "organization", "name": HIDDEN_NAME}
    )

    # When cara approves it, so the organization comes from ben's Team, which ana's does not read
    await approved(cara, proposal["id"])
    total, created = found(await cara.get("/api/objects", params={"q": HIDDEN_NAME}))
    assert total == 1
    object_id = created[0]

    # Then ana neither finds nor opens it
    assert found(await ana.get("/api/objects", params={"q": HIDDEN_NAME})) == (0, [])
    await same_404(ana, f"/api/objects/{object_id}", "/api/objects/no-such-id", "Object not found")

    # And no workspace, brief, action log or change feed of hers names it or holds the proposal
    assert await naming(ana, object_id, proposal["id"]) == []

    # And cara, who reads ben's Team's source, still reads the approved proposal
    assert HIDDEN_NAME in (await cara.get("/api/workspace")).text

    # When the organization is later deleted, so only its history holds ben's Team's values
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await delete_records(session, "object", [object_id], Cause("test", "setup", "gone"))
    finally:
        await database.close()

    # Then ana's surfaces still leave the proposal out
    assert await naming(ana, object_id, proposal["id"]) == []


async def test_a_filter_on_the_objects_name_is_refused_with_422(
    client: httpx.AsyncClient, shipping: None
) -> None:
    # Given the shipment type, which declares a property called name
    # When an object set filters on name
    response = await query(
        client,
        types=["shipment"],
        filters=[{"property": "name", "op": "equals", "value": "HL-1"}],
    )

    # Then it is refused, pointing at the filter's property, and told to search with q instead
    assert response.status_code == 422, response.text
    assert response.json() == {"detail": {"path": "set.filters.0.property", "message": NAME_FILTER}}


async def test_a_revision_preview_never_shows_another_teams_earlier_values_or_records(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    developer, ana, vic, cara = (
        client_as(name) for name in ("local-developer", "ana", "vic", "cara")
    )

    # Given a People dataset whose rows P-901 and P-902 come from ana's approved upload
    dataset_id, version = await people(developer, {"nationality": "nationality"})
    base = f"/api/datasets/{dataset_id}"
    mine = accepted(await upload(ana, dataset_id, SECRET_ROWS))
    first = await previewed(
        ana, settings, dataset_id, await preview_request(ana, mine["id"], version)
    )
    await approved_revision(developer, first)
    records = {row: stable_id(dataset_id, row) for row in ("P-901", "P-902")}
    for record in records.values():
        await same_404(vic, f"/api/objects/{record}", "/api/objects/no-such-id", "Object not found")

    # When vic, who reads none of ana's sources, previews his own row P-901
    theirs = accepted(await upload(vic, dataset_id, OTHER_ROWS))
    request = await preview_request(vic, theirs["id"], version)
    revision = await previewed(vic, settings, dataset_id, request)

    # Then his preview shows P-901 as a new row, and P-902 not at all
    assert revision["changes"] == [
        {"source_id": "P-901", "record_id": None, "status": "new", "fields": []}
    ]
    assert revision["counts"] == {"new": 1, "unchanged": 0, "changed": 0, "missing": 0, "errors": 0}

    # And no answer that shows the revision names ana's records or values
    hidden = (*records.values(), *SECRET_WORDS)
    answers = [
        await vic.get(f"{base}/revisions/{revision['id']}"),
        await vic.get(f"{base}/revisions"),
        await vic.post(f"{base}/previews", json=request),
        await vic.get("/api/operations"),
    ]
    assert [unnamed(answer, hidden) for answer in answers] == [[], [], [], []]

    # And cara, who reads every source, sees what the preview compared
    stored = accepted(await cara.get(f"{base}/revisions/{revision['id']}"))
    assert stored["changes"] == [
        {
            "source_id": "P-901",
            "record_id": records["P-901"],
            "status": "changed",
            "fields": [
                {
                    "field": "$display_name",
                    "before_present": True,
                    "before": "Zed Secretname",
                    "after_present": True,
                    "after": "Zed Other",
                },
                {
                    "field": "nationality",
                    "before_present": True,
                    "before": "Ruritanian",
                    "after_present": True,
                    "after": "Freedonian",
                },
            ],
        },
        {"source_id": "P-902", "record_id": records["P-902"], "status": "missing", "fields": []},
    ]

    # When local-developer approves vic's revision and ana previews her own rows again
    await approved_revision(developer, stored)
    again = await previewed(
        ana, settings, dataset_id, await preview_request(ana, mine["id"], version)
    )

    # Then her rows are unchanged to her, and none of vic's values reach her
    assert again["changes"] == [
        {"source_id": "P-901", "record_id": records["P-901"], "status": "unchanged", "fields": []},
        {"source_id": "P-902", "record_id": records["P-902"], "status": "unchanged", "fields": []},
    ]
    assert again["counts"] == {"new": 0, "unchanged": 2, "changed": 0, "missing": 0, "errors": 0}
    answers = [
        await ana.get(f"{base}/revisions/{again['id']}"),
        await ana.get(f"{base}/revisions"),
        await ana.get("/api/operations"),
    ]
    assert [unnamed(answer, OTHER_WORDS) for answer in answers] == [[], [], []]

    # And cara still sees that the preview compared ana's rows with vic's values
    compared = accepted(await cara.get(f"{base}/revisions/{again['id']}"))
    assert [(c["source_id"], c["status"]) for c in compared["changes"]] == [
        ("P-901", "changed"),
        ("P-902", "unchanged"),
    ]
    assert [(f["before"], f["after"]) for f in compared["changes"][0]["fields"]] == [
        ("Zed Other", "Zed Secretname"),
        ("Freedonian", "Ruritanian"),
    ]


async def test_an_approver_who_cannot_read_every_record_a_revision_touches_is_refused(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    developer, ana, ben, cara, gil = (
        client_as(name) for name in ("local-developer", "ana", "ben", "cara", "gil")
    )

    # Given people P-901 and P-902 from local-developer's revision, in the root Team's source
    dataset_id, version = await people(developer, {"nationality": "nationality"})
    base = f"/api/datasets/{dataset_id}"
    roots = accepted(await upload(developer, dataset_id, SECRET_ROWS))
    await approved_revision(
        gil,
        await previewed(
            developer, settings, dataset_id, await preview_request(developer, roots["id"], version)
        ),
    )

    # And ana's revision, which compares her row P-901 with those records
    mine = accepted(await upload(ana, dataset_id, OTHER_ROWS))
    revision = await previewed(
        ana, settings, dataset_id, await preview_request(ana, mine["id"], version)
    )
    stored = accepted(await cara.get(f"{base}/revisions/{revision['id']}"))
    assert [c["status"] for c in stored["changes"]] == ["changed", "missing"]

    # When ben, of the Team above hers, who reads her upload but not the root's records, approves
    response = await ben.post(
        f"{base}/revisions/{revision['id']}/approve",
        json={
            "source_sha256": stored["source_sha256"],
            "mapping_version": stored["mapping_version"],
            "preview_digest": stored["preview_digest"],
            "expected_version": stored["expected_version"],
            "request_id": str(uuid4()),
            "acknowledged": True,
        },
    )

    # Then the read rule refuses him, and the revision still waits
    assert (response.status_code, response.json()) == (
        403,
        {"detail": "You can't read every record or document this change touches"},
    )
    assert accepted(await cara.get(f"{base}/revisions/{revision['id']}"))["status"] == "ready"

    # And cara, who reads every record it touches, approves it
    assert (await approved_revision(cara, stored))["status"] == "approved"


async def test_identical_bytes_from_another_team_never_change_a_readers_own_upload_or_evidence(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    developer, ana, vic = (client_as(name) for name in ("local-developer", "ana", "vic"))

    # Given ana's approved upload of two people
    dataset_id, version = await people(developer, {})
    mine = accepted(await upload(ana, dataset_id, TWO_PEOPLE))
    revision = await approved_revision(
        developer,
        await previewed(ana, settings, dataset_id, await preview_request(ana, mine["id"], version)),
    )
    evidence = {row: stable_id(revision["id"], row, "source") for row in ("Q-1", "Q-2")}
    seen = await what_she_sees(ana, dataset_id, mine["id"], revision["id"], evidence["Q-1"])
    listing, source, _, download = seen.values()
    assert [(u["row_count"], len(u["sample_rows"])) for u in json.loads(listing[1])] == [(2, 2)]
    assert (source, download) == ((200, TWO_PEOPLE), (200, TWO_PEOPLE))

    # When vic, whose Team cannot read hers, uploads the same bytes to a dataset of his own
    copies, copy_version = await people(developer, {})
    theirs = accepted(await upload(vic, copies, TWO_PEOPLE))
    assert theirs["source_sha256"] == mine["source_sha256"]

    # Then nothing ana sees of her upload, revision or evidence changes
    assert await what_she_sees(ana, dataset_id, mine["id"], revision["id"], evidence["Q-1"]) == seen

    # When vic previews his copy and local-developer approves it, so his rows of those bytes
    # become evidence of his Team's source
    other = await approved_revision(
        developer,
        await previewed(
            vic, settings, copies, await preview_request(vic, theirs["id"], copy_version)
        ),
    )
    assert [c["status"] for c in other["changes"]] == ["new", "new"]

    # Then nothing ana sees changes either
    assert await what_she_sees(ana, dataset_id, mine["id"], revision["id"], evidence["Q-1"]) == seen

    # And each downloads the evidence of their own copy, and only that
    await same_404(
        vic,
        f"/api/evidence/{evidence['Q-1']}/download",
        "/api/evidence/no-such-id/download",
        "Evidence not found",
    )
    own = await vic.get(f"/api/evidence/{stable_id(other['id'], 'Q-1', 'source')}/download")
    assert (own.status_code, own.content) == (200, TWO_PEOPLE)

    # When ana's row Q-2 moves to a source only the root Team reads
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            secret = await org_fixture.register_source(
                session, "Secret", readers=(org_store.ROOT.id,)
            )
            await org_fixture.move_to_source(session, "evidence", [evidence["Q-2"]], secret)
    finally:
        await database.close()

    # Then her upload leaves that row out, and the file that holds it is no longer hers to
    # download, through her upload or through her other row's evidence
    listed = accepted(await ana.get(f"/api/datasets/{dataset_id}/uploads"))
    assert [(u["row_count"], len(u["sample_rows"])) for u in listed] == [(1, 1)]
    await same_404(
        ana,
        f"/api/datasets/{dataset_id}/uploads/{mine['id']}/source",
        f"/api/datasets/{dataset_id}/uploads/{uuid4()}/source",
        "Upload not found",
    )
    await same_404(
        ana,
        f"/api/evidence/{evidence['Q-1']}/download",
        "/api/evidence/no-such-id/download",
        "Evidence not found",
    )


async def test_a_readers_own_earlier_values_stay_in_her_revision_previews(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    developer, ana = (client_as(name) for name in ("local-developer", "ana"))

    # Given ana's approved row P-901, which her second approved upload renamed (a changed row
    # writes its new values, not a new name candidate)
    dataset_id, version = await people(developer, {"nationality": "nationality"})
    for content in (SECRET_ROWS, b"id,name,nationality\nP-901,Zed Renamed,Ruritanian\n"):
        rows = accepted(await upload(ana, dataset_id, content))
        await approved_revision(
            developer,
            await previewed(
                ana, settings, dataset_id, await preview_request(ana, rows["id"], version)
            ),
        )

    # When she previews a third upload that renames it again
    third = accepted(
        await upload(ana, dataset_id, b"id,name,nationality\nP-901,Zed Third,Ruritanian\n")
    )
    revision = await previewed(
        ana, settings, dataset_id, await preview_request(ana, third["id"], version)
    )

    # Then her preview compares it with her own earlier name, which she reads
    assert revision["changes"][0] == {
        "source_id": "P-901",
        "record_id": stable_id(dataset_id, "P-901"),
        "status": "changed",
        "fields": [
            {
                "field": "$display_name",
                "before_present": True,
                "before": "Zed Renamed",
                "after_present": True,
                "after": "Zed Third",
            }
        ],
    }


async def test_a_values_lineage_shows_no_more_of_its_revision_than_the_revision_route(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    developer, ana, vic = (client_as(name) for name in ("local-developer", "ana", "vic"))

    # Given a People dataset whose rows P-901 and P-902 come from ana's approved upload
    dataset_id, version = await people(developer, {"nationality": "nationality"})
    base = f"/api/datasets/{dataset_id}"
    mine = accepted(await upload(ana, dataset_id, SECRET_ROWS))
    await approved_revision(
        developer,
        await previewed(ana, settings, dataset_id, await preview_request(ana, mine["id"], version)),
    )
    records = {row: stable_id(dataset_id, row) for row in ("P-901", "P-902", "P-903")}

    # And vic's approved upload of P-901 again and of P-903, a person of his own
    theirs = accepted(await upload(vic, dataset_id, VIC_ROWS))
    request = await preview_request(vic, theirs["id"], version)
    revision = await approved_revision(
        developer, await previewed(vic, settings, dataset_id, request)
    )

    # When vic opens P-903 and the lineage of its nationality
    detail = accepted(await vic.get(f"/api/objects/{records['P-903']}"))
    [nationality] = [c for c in detail["assertions"] if c["property_name"] == "nationality"]
    lineage = accepted(
        await vic.get(f"/api/objects/{records['P-903']}/assertions/{nationality['id']}/lineage")
    )

    # Then the lineage holds none of ana's values, rows or records, which he can't open
    for record in (records["P-901"], records["P-902"]):
        await same_404(vic, f"/api/objects/{record}", "/api/objects/no-such-id", "Object not found")
    hers = (records["P-901"], records["P-902"], *SECRET_WORDS)
    assert [word for word in hers if word in json.dumps(lineage)] == []

    # And it shows exactly the revision and the upload that his own routes show him
    assert lineage["revision"] == accepted(await vic.get(f"{base}/revisions/{revision['id']}"))
    assert [lineage["upload"]] == [
        item for item in accepted(await vic.get(f"{base}/uploads")) if item["id"] == theirs["id"]
    ]
    assert [(c["source_id"], c["status"]) for c in lineage["revision"]["changes"]] == [
        ("P-901", "new"),
        ("P-903", "new"),
    ]


async def test_a_description_never_follows_its_objects_name_into_another_source(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    ana, cara, gil = (client_as(name) for name in ("ana", "cara", "gil"))

    # Given Q9, named and described by ICA, which ana reads only by its older SPF name
    await quiet_corp(settings)
    before = await quiet_on(ana)

    # When cara proposes showing its SPF name and gil approves, so the SPF name is its primary
    selection = await select_value(cara, "Q9", "Q9-name-spf")
    await approved(gil, selection["id"])

    # Then ana reads ICA's description on no surface, before or after
    assert (before, await quiet_on(ana)) == ([], [])
    seen = accepted(await ana.get("/api/objects/Q9"))
    assert (seen["object"]["name"], seen["object"]["description"]) == ("Quiet Public Name", "")
    assert "description_source_id" not in seen["object"]
    assert "seed-ica" not in seen["source_labels"]

    # And cara, who reads ICA, sees the description with its own source under the pinned name
    shown = accepted(await cara.get("/api/objects/Q9"))
    record = shown["object"]
    assert (record["name"], record["name_source_id"], record["pinned"]) == (
        "Quiet Public Name",
        "seed-spf",
        {NAME_KEY: "Q9-name-spf"},
    )
    assert (record["description"], record["description_source_id"]) == (QUIET, "seed-ica")
    assert shown["source_labels"]["seed-ica"] == "ICA"


async def test_a_newer_name_from_another_source_leaves_the_description_with_its_own(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    ana, cara = client_as("ana"), client_as("cara")

    # Given Q9, named and described by ICA
    await quiet_corp(settings)

    # When a newer SPF name is recorded, so it becomes Q9's primary name without a pin
    renamed = PropertyAssertion(
        id="Q9-name-spf-june",
        object_id="Q9",
        property_name=NAME_KEY,
        value="Quiet Renamed Corp",
        data_source_id="seed-spf",
        source_date=date(2026, 6, 1),
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await add_assertions(session, [renamed], QUIET_CAUSE)
    finally:
        await database.close()

    # Then ana reads Q9 under the SPF name and its description on no surface
    assert await quiet_on(ana) == []
    seen = accepted(await ana.get("/api/objects/Q9"))
    assert (seen["object"]["name"], seen["object"]["description"]) == ("Quiet Renamed Corp", "")

    # And cara reads the SPF name with the description that stays ICA's
    record = accepted(await cara.get("/api/objects/Q9"))["object"]
    assert (record["name"], record["name_source_id"], record.get("pinned")) == (
        "Quiet Renamed Corp",
        "seed-spf",
        None,
    )
    assert (record["description"], record["description_source_id"]) == (QUIET, "seed-ica")


async def test_a_value_selection_never_shows_a_description_its_reader_cannot_read(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    ana, cara = client_as("ana"), client_as("cara")

    # Given Q9, described by ICA, whose SPF name is pinned, so ana reads Q9 by a name of hers
    await quiet_corp(settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await pin_value(session, "Q9", "Q9-name-spf", 1, QUIET_CAUSE)
    finally:
        await database.close()

    # When cara proposes showing Q9's SPF country, recording Q9 as she sees it, description included
    selection = await select_value(cara, "Q9", "Q9-country-spf")

    # Then ana's workspace and Q9's detail hold neither the proposal nor the description
    workspace = accepted(await ana.get("/api/workspace"))
    assert selection["id"] not in {proposal["id"] for proposal in workspace["proposals"]}
    seen = accepted(await ana.get("/api/objects/Q9"))
    assert seen["property_decisions"] == []
    assert await quiet_on(ana) == []

    # And cara's Q9 detail lists the pending decision with the description and its source
    decisions = accepted(await cara.get("/api/objects/Q9"))["property_decisions"]
    assert [
        (
            decision["proposal_id"],
            decision["change"]["object_description"],
            decision["change"]["object_description_source_id"],
        )
        for decision in decisions
    ] == [(selection["id"], QUIET, "seed-ica")]


async def test_a_descriptions_source_is_labelled_wherever_the_description_shows(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    ana, cara = client_as("ana"), client_as("cara")

    # Given Q8, named only by SPF and described by ICA, so ICA labels nothing else of it
    await described_corp(settings)

    # When ana, who reads SPF but not ICA, and cara, who reads both, open it
    seen = accepted(await ana.get("/api/objects/Q8"))
    shown = accepted(await cara.get("/api/objects/Q8"))

    # Then cara's labels name the description's source, and ana's only the SPF she reads
    assert (shown["object"]["description"], shown["object"]["description_source_id"]) == (
        QUIET,
        "seed-ica",
    )
    assert shown["source_labels"] == {"seed-spf": "SPF", "seed-ica": "ICA"}
    assert (seen["object"]["description"], seen["source_labels"]) == ("", {"seed-spf": "SPF"})

    # When cara proposes showing Q8's SPF name, recording its description, which is then removed
    selection = await select_value(cara, "Q8", "Q8-name-spf")
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            stored = await get_object(session, "Q8")
            assert stored is not None
            bare = stored.model_copy(
                update={
                    "description": "",
                    "description_source_id": "",
                    "version": stored.version + 1,
                }
            )
            await overwrite_object(session, bare, stored.version, QUIET_CAUSE)
    finally:
        await database.close()

    # Then cara's Q8 still labels ICA, for the decision that recorded the description
    shown = accepted(await cara.get("/api/objects/Q8"))
    assert (shown["object"]["description"], shown["object"].get("description_source_id")) == (
        "",
        None,
    )
    assert [
        (decision["proposal_id"], decision["change"]["object_description_source_id"])
        for decision in shown["property_decisions"]
    ] == [(selection["id"], "seed-ica")]
    assert shown["source_labels"] == {"seed-spf": "SPF", "seed-ica": "ICA"}

    # And ana's Q8 holds neither the decision nor an ICA label
    seen = accepted(await ana.get("/api/objects/Q8"))
    assert (seen["property_decisions"], seen["source_labels"]) == ([], {"seed-spf": "SPF"})
    assert QUIET not in json.dumps(seen)


async def test_a_trigger_never_fires_on_a_value_its_activator_cannot_read(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    readers = {name: client_as(name) for name in ("ana", "ben")}
    ben = readers["ben"]

    # Given ben's Team no longer reads ICA, and two nationality watches that ana drafted and ben
    # activated, one of them citing the change's source
    await revoked(settings, "T0002", "seed-ica")
    for watch in WATCHES:
        await watching(readers["ana"], ben, watch)
    quiet = ({watch["id"]: [] for watch in WATCHES}, [], "Malaysian")
    assert {name: await seen_by(reader) for name, reader in readers.items()} == {
        "ana": quiet,
        "ben": quiet,
    }

    # When a newer ICA nationality citing ICA's E3 becomes P2's primary
    await nationalities(
        settings, ("P2-nationality-ica", "Thai", "seed-ica", date(2026, 6, 1), "E3", ICA_QUOTE)
    )

    # Then neither watch fires: ben and ana still read P2's CNB nationality, and find no firing
    # and no drafted proposal
    assert await evaluated(settings) == 0
    assert {name: await seen_by(reader) for name, reader in readers.items()} == {
        "ana": quiet,
        "ben": quiet,
    }

    # When one write records a newer CNB nationality, which changes what ben reads, and an older
    # ICA nationality citing E3
    await nationalities(
        settings,
        (
            "P2-nationality-cnb",
            "Singaporean",
            "seed-cnb-surveillance",
            date(2026, 7, 1),
            "E4",
            CNB_QUOTE,
        ),
        ("P2-nationality-ica-old", "Indonesian", "seed-ica", date(2026, 1, 15), "E3", ICA_QUOTE),
    )

    # Then each watch fires once for P2, and the cited one cites the CNB value's E4, never E3
    assert await evaluated(settings) == 2
    firings = await fired(ben)
    assert {
        key: [(f["object_id"], f["outcome"]) for f in found] for key, found in firings.items()
    } == {
        "nationality_cited": [("P2", "proposed")],
        "nationality_watch": [("P2", "proposed")],
    }
    proposals = {p["id"]: p for p in accepted(await ben.get("/api/workspace"))["proposals"]}
    drafted = proposals[firings["nationality_cited"][0]["proposal_id"]]
    assert (drafted["evidence_ids"], drafted["citation"]["quote"]) == (["E4"], CNB_QUOTE)
    seen = {name: await seen_by(reader) for name, reader in readers.items()}
    assert seen["ben"][2] == "Singaporean"

    # When a newer ICA nationality becomes the primary again, and then a newer CNB one holding
    # the value ben already reads replaces it
    for value in (
        ("P2-nationality-ica-new", "Thai", "seed-ica", date(2026, 8, 1), "E3", ICA_QUOTE),
        (
            "P2-nationality-cnb-new",
            "Singaporean",
            "seed-cnb-surveillance",
            date(2026, 9, 1),
            "E4",
            CNB_QUOTE,
        ),
    ):
        await nationalities(settings, value)

        # Then neither change fires a watch, since what ben reads stays the same
        assert await evaluated(settings) == 0, value[0]
        assert {name: await seen_by(reader) for name, reader in readers.items()} == seen, value[0]

    # And both watches are still active
    entries = accepted(await ben.get("/api/triggers"))
    assert {e["definition"]["id"]: e["status"] for e in entries} == {
        "nationality_cited": "active",
        "nationality_watch": "active",
    }


async def test_a_value_selection_shows_its_candidates_lineage_only_to_readers_of_its_evidence(
    client_as: Clients, settings: Settings, qa_fixture: None
) -> None:
    ana, ben, cara = (client_as(name) for name in ("ana", "ben", "cara"))

    # Given O1's SPF country citing E1, whose lineage joins a row of ICA's E3, and ben's Team no
    # longer reading CNB Surveillance, so ben reads SPF and ICA but not every source in use; his
    # Team reads cara's Team source T0001, so her proposals are his to read (D11)
    await derived_country(settings)
    await revoked(settings, "T0002", "seed-cnb-surveillance")
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.grant_source(session, "T0002", "T0001")
        async with database.sessions() as session:
            assert await visibility_for(session, Identity(id="ben")) is not ALLOW_ALL
    finally:
        await database.close()

    # When cara, who reads every source, proposes showing that value, recording it with its lineage
    selection = await select_value(cara, "O1", "O1-country-derived")

    # Then ana, who reads SPF but not ICA, finds neither the proposal nor the lineage anywhere
    answers = {path: await ana.get(path) for path in LINEAGE_SURFACES}
    assert {
        path: (
            answer.status_code,
            [w for w in (selection["id"], LINEAGE_QUOTE) if w in answer.text],
        )
        for path, answer in answers.items()
    } == dict.fromkeys(LINEAGE_SURFACES, (200, []))

    # And her O1 shows the value itself without its lineage, as it did before the proposal
    seen = accepted(answers["/api/objects/O1"])
    [value] = [a for a in seen["assertions"] if a["id"] == "O1-country-derived"]
    assert "transformation" not in value["metadata"]

    # And ben and cara, who read SPF and ICA, see the pending decision with its lineage
    for reader in (ben, cara):
        decisions = accepted(await reader.get("/api/objects/O1"))["property_decisions"]
        assert [
            (
                decision["proposal_id"],
                decision["change"]["assertion"]["metadata"]["transformation"]["join"]["raw_source"][
                    "quote"
                ],
            )
            for decision in decisions
        ] == [(selection["id"], LINEAGE_QUOTE)]
