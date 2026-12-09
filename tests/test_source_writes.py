import json
import re
from collections.abc import Callable, Iterable
from contextlib import AsyncExitStack
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from dataset_backup_fixture import ORG_CREATED_AT, history_backup
from fastapi import FastAPI, HTTPException
from qa_graph import load_qa_graph
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession
from test_chat_backup import read_backup
from test_chat_backup import restore_settings as restore_settings
from test_database_isolation import EARLIER_BUILD, MARKER, schema_holding, tables
from test_import_api import jade  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_import_backup import rewrite
from type_change_support import ASSERTIONS, EVIDENCE, SHIPMENT

from harbor import action_store, org_store
from harbor.action_registry import BUILTINS
from harbor.config import Settings
from harbor.database import RETIRED_TABLES, Database, ForeignSchema
from harbor.ids import stable_id
from harbor.main import create_app
from harbor.maintenance import SOURCES_MALFORMED, MaintenanceError, export_backup, import_backup
from harbor.maintenance_contracts import BackupDataSource, BackupTeam
from harbor.ontograph_seed_source import SEED_SOURCE_IDS
from harbor.ontology_contracts import (
    NAME_KEY,
    EndpointPair,
    LinkType,
    ObjectRecord,
    ObjectType,
    OntologySnapshot,
    PropertyAssertion,
    PropertyDefinition,
)
from harbor.ontology_writes import (
    ROOT_SOURCE,
    Cause,
    StaleRecordError,
    add_assertions,
    create_objects,
    delete_records,
    pin_value,
)
from harbor.source_policy import SourcePolicy, payload_sources
from harbor.store import load_workspace, save_workspace_with_ontology
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
APP: Final = Path(__file__).resolve().parents[1]
MARKING_TABLES: Final = (
    "markings",
    "marking_clearances",
    "evidence_marks",
    "upload_marks",
    "import_marks",
)
COLUMNS: Final = {
    ("ontology_objects", "name_source_id"): ("character varying", 100, "NO", None),
    ("ontology_objects", "property_sources"): ("jsonb", None, "NO", "'{}'::jsonb"),
    ("ontology_objects", "description_source_id"): ("character varying", 100, "YES", None),
    ("ontology_assertions", "property_name"): ("character varying", 80, "NO", None),
    ("ontology_assertions", "evidence_id"): ("character varying", 80, "YES", None),
    ("ontology_assertions", "data_source_id"): ("character varying", 100, "NO", None),
    ("ontology_assertions", "source_date"): ("date", None, "YES", None),
    ("ontology_assertions", "security_level"): ("smallint", None, "YES", None),
    ("ontology_assertions", "reference"): ("text", None, "YES", None),
    ("ontology_assertions", "pinned"): ("boolean", None, "NO", "false"),
    ("ontology_assertions", "recorded_at"): ("timestamp with time zone", None, "NO", None),
    ("ontology_links", "data_source_id"): ("character varying", 100, "NO", None),
    ("evidence", "data_source_id"): ("character varying", 100, "NO", None),
    ("dataset_uploads", "data_source_id"): ("character varying", 100, "NO", None),
    ("trigger_states", "readable_sources"): ("jsonb", None, "NO", None),
}
SOURCE_KEYS: Final = {
    ("ontology_objects", "name_source_id"),
    ("ontology_objects", "description_source_id"),
    ("ontology_assertions", "data_source_id"),
    ("ontology_links", "data_source_id"),
    ("evidence", "data_source_id"),
    ("dataset_uploads", "data_source_id"),
}
COLUMN_SHAPES: Final = text(
    "SELECT table_name, column_name, data_type, character_maximum_length, is_nullable, "
    "column_default FROM information_schema.columns WHERE table_schema = :schema"
)
CONSTRAINTS: Final = text(
    "SELECT t.relname, c.contype::text AS contype, pg_get_constraintdef(c.oid) AS definition "
    "FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
    "JOIN pg_namespace n ON n.oid = t.relnamespace WHERE n.nspname = :schema"
)
TRIGGER_NAMES: Final = text(
    "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = :schema AND NOT t.tgisinternal"
)
RELATION_GONE: Final = text("SELECT to_regclass(quote_ident(:schema) || '.' || :name) IS NULL")
FUNCTION_THERE: Final = text(
    "SELECT to_regprocedure(quote_ident(:schema) || '.harbor_check_property_sources()') IS NOT NULL"
)
FOREIGN_KEY: Final = re.compile(r"FOREIGN KEY \((\w+)\) REFERENCES data_sources\(id\)")
SOURCES_IN_USE: Final = text(
    "SELECT name_source_id FROM ontology_objects "
    "UNION SELECT s.value FROM ontology_objects o, jsonb_each_text(o.property_sources) AS s "
    "UNION SELECT data_source_id FROM ontology_assertions "
    "UNION SELECT data_source_id FROM ontology_links "
    "UNION SELECT data_source_id FROM evidence "
    "UNION SELECT data_source_id FROM dataset_uploads"
)
OBJECT_ROW: Final = text(
    "SELECT name, name_source_id, property_sources, version, payload "
    "FROM ontology_objects WHERE id = :id"
)
CANDIDATE_ROWS: Final = text(
    "SELECT id, property_name, evidence_id, data_source_id, source_date, security_level, "
    "reference, pinned, recorded_at, payload FROM ontology_assertions "
    "WHERE object_id = :id ORDER BY id"
)
PRIMARY: Final = text(
    "SELECT version, payload -> 'properties' ->> 'nationality', "
    "property_sources ->> 'nationality' FROM ontology_objects WHERE id = :id"
)
HISTORY: Final = text(
    "SELECT kind, record_id, version, operation, payload FROM ontology_record_versions "
    "WHERE cause_id = :cause ORDER BY id"
)
XMINS: Final = text(
    "SELECT 'object:' || id || ':' || xmin FROM ontology_objects UNION ALL "
    "SELECT 'link:' || id || ':' || xmin FROM ontology_links UNION ALL "
    "SELECT 'assertion:' || id || ':' || xmin FROM ontology_assertions ORDER BY 1"
)
DESCRIPTIONS: Final = text(
    "SELECT id, description_source_id, payload ->> 'description' AS description, "
    "payload ->> 'description_source_id' AS recorded FROM ontology_objects ORDER BY id"
)
DESCRIBED_HISTORY: Final = text(
    "SELECT record_id, version, payload ->> 'description_source_id' AS source "
    "FROM ontology_record_versions WHERE kind = 'object' AND payload IS NOT NULL ORDER BY id"
)
HISTORY_SOURCES: Final = text(
    "SELECT s.id FROM ontology_record_versions v CROSS JOIN LATERAL (VALUES "
    "(v.payload ->> 'name_source_id'), (v.payload ->> 'data_source_id'), "
    "(v.payload ->> 'description_source_id')) AS s(id) WHERE s.id <> '' "
    "UNION SELECT p.value FROM ontology_record_versions v CROSS JOIN LATERAL "
    "jsonb_each_text(COALESCE(v.payload -> 'property_sources', '{}'::jsonb)) AS p"
)
CAUSE_CALL: Final = re.compile(r"\bCause\(")
PERSON: Final = ObjectType(
    id="person",
    label="Person",
    properties=[
        PropertyDefinition(name="nationality", label="Nationality", kind="text"),
        PropertyDefinition(name="country", label="Country", kind="text", nullable=True),
    ],
)
ADA: Final = ObjectRecord(
    id="P9", type_id="person", name="Ada Lim", properties={"nationality": "Singaporean"}
)
SETUP: Final = Cause("test", "setup", "test")
CAUSE: Final = Cause("reviewer-1", "proposal", "proposal-1")
SPF_CAUSE: Final = Cause(
    "reviewer-1", "proposal", "proposal-1", source_id="seed-spf", source_date=date(2026, 1, 5)
)
PIN: Final = Cause("reviewer-1", "proposal", "pin-1")
QUOTE: Final = "works for Northwind Trading"
ORGANIZATION: Final = {"object_type": "organization", "name": "Harbour Logistics"}
INVESTIGATOR: Final = "investigator"
INVESTIGATOR_BEARER: Final = "investigator-development-token-for-tests-only"
PEOPLE: Final = b"id,name,country\n001,Ada,GB\n002,Bea,US\n"
STALE: Final = "^Object or assertion changed; create a new proposal$"
SOURCE_MISSING: Final = "A backed-up value names a data source the backup does not hold"
INCONSISTENT: Final = "Ontology history entry is inconsistent"
SOURCE_FIELDS: Final = ("name_source_id", "property_sources", "description_source_id")
DAMAGED_HISTORY: Final[dict[str, tuple[dict[str, Any], tuple[str, ...], str]]] = {
    "garbled": ({"property_sources": "x"}, (), INCONSISTENT),
    "numeric": ({"name_source_id": 7}, (), INCONSISTENT),
    "missing": ({}, SOURCE_FIELDS, SOURCE_MISSING),
}
KNOWS: Final = LinkType(
    id="knows", label="Knows", allowed_pairs=[EndpointPair(source="person", target="person")]
)
QUIET_WORDS: Final = "secret description words"
SPF_READER: Final = SourcePolicy(frozenset({"T0003", "seed-cnb-surveillance", "seed-spf"}))
FINANCIAL_CRIME: Final = BackupDataSource(
    id="T0004",
    kind="team",
    label="Financial crime Singapore APAC (T0004)",
    team_id="T0004",
    created_at=ORG_CREATED_AT,
)
FINANCIAL_CRIME_TEAM: Final = BackupTeam(
    id="T0004",
    parent_id="T0001",
    department="Financial crime",
    market="Singapore",
    region="APAC",
    function="read",
    version=1,
    access_version=1,
    created_at=ORG_CREATED_AT,
)


@pytest.fixture
async def qa_fixture(settings: Settings, org: org_fixture.Org) -> None:
    await load_qa_graph(settings)


def canonical(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def value_id(object_id: str, key: str, value: object, source: str) -> str:
    return stable_id("value", object_id, key, canonical(value), source)


def nationality(
    candidate_id: str, value: str, source: str, dated: date | None = None
) -> PropertyAssertion:
    return PropertyAssertion(
        id=candidate_id,
        object_id="P9",
        property_name="nationality",
        value=value,
        data_source_id=source,
        source_date=dated,
    )


async def person_type(
    settings: Settings, *labels: str, objects: Iterable[ObjectRecord] = ()
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for label in labels:
                await org_fixture.register_source(session, label)
            current = await load_workspace(session, locked=True, ontology=False)
            snapshot = OntologySnapshot(
                object_types=[PERSON], link_types=[], objects=list(objects), assertions=[], links=[]
            )
            await save_workspace_with_ontology(
                session, current.model_copy(update={"ontology": snapshot}), SETUP
            )
    finally:
        await database.close()


async def rows(
    connection: AsyncConnection | AsyncSession, statement: Any, **values: Any
) -> list[dict[str, Any]]:
    return [dict(row) for row in (await connection.execute(statement, values)).mappings()]


async def history(database: Database, cause_id: str) -> list[tuple[str, str, int, str]]:
    async with database.engine.connect() as connection:
        found = await rows(connection, HISTORY, cause=cause_id)
    return [(r["kind"], r["record_id"], r["version"], r["operation"]) for r in found]


async def sources_in_use(settings: Settings) -> set[str]:
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            return set(await connection.scalars(SOURCES_IN_USE))
    finally:
        await database.close()


async def stored_ontology(settings: Settings) -> OntologySnapshot:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            workspace = await load_workspace(session)
    finally:
        await database.close()
    assert workspace.ontology is not None
    return workspace.ontology


async def refusal(settings: Settings, statement: str) -> DBAPIError:
    database = Database(settings)
    try:
        with pytest.raises(DBAPIError) as refused:
            async with database.engine.begin() as connection:
                await connection.execute(text(statement))
    finally:
        await database.close()
    return refused.value


def sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


async def propose(client: httpx.AsyncClient, action: str, parameters: dict[str, str]) -> Any:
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


async def approve(client: httpx.AsyncClient, proposal_id: str) -> None:
    response = await client.post(
        f"/api/proposals/{proposal_id}/review", json={"decision": "approved"}
    )
    assert response.status_code == 200, response.text


def proposal_date(proposal: dict[str, Any]) -> date:
    return datetime.fromisoformat(proposal["proposed_at"]).astimezone(UTC).date()


def signed_in(app: FastAPI, token: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": f"Bearer {token}"},
    )


def accepted(response: httpx.Response) -> Any:
    assert response.status_code in (200, 201, 202), response.text
    return response.json()


async def test_the_baseline_has_the_source_columns_and_no_marking_tables(
    settings: Settings,
) -> None:
    # Given a schema that harbor init has just built
    database = Database(settings)
    schema = {"schema": settings.database_schema}
    try:
        # When its columns, constraints, triggers and the marking tables are looked up
        async with database.engine.connect() as connection:
            shapes = {
                (r["table_name"], r["column_name"]): (
                    r["data_type"],
                    r["character_maximum_length"],
                    r["is_nullable"],
                    r["column_default"],
                )
                for r in await rows(connection, COLUMN_SHAPES, **schema)
            }
            constraints = await rows(connection, CONSTRAINTS, **schema)
            triggers = {
                (r["relname"], r["tgname"]) for r in await rows(connection, TRIGGER_NAMES, **schema)
            }
            gone = {
                name: await connection.scalar(RELATION_GONE, {**schema, "name": name})
                for name in MARKING_TABLES
            }
            checker = await connection.scalar(FUNCTION_THERE, schema)
    finally:
        await database.close()

    # Then every source column has the planned type, length, nullability and default
    assert {key: shapes.get(key) for key in COLUMNS} == COLUMNS

    # And each one names a registered data source
    keys = {
        (r["relname"], match[1])
        for r in constraints
        if r["contype"] == "f" and (match := FOREIGN_KEY.search(r["definition"]))
    }
    assert keys >= SOURCE_KEYS

    # And an upload is unique per dataset, digest and data source
    assert [
        r["definition"]
        for r in constraints
        if (r["relname"], r["contype"]) == ("dataset_uploads", "u")
    ] == ["UNIQUE (dataset_id, source_sha256, data_source_id)"]

    # And no column is about markings, and the five marking tables are gone
    assert [key for key in shapes if "marking" in key[1]] == []
    assert gone == dict.fromkeys(MARKING_TABLES, True)

    # And the property-sources trigger joins the other twenty-three
    assert len(triggers) == 24
    assert ("ontology_objects", "ontology_objects_property_sources") in triggers
    assert checker is True


def test_retired_tables_name_every_table_a_later_baseline_removed() -> None:
    # When the guard's retired tables are read
    # Then they are the Wave 1 memberships table and the five marking tables
    assert RETIRED_TABLES == frozenset({"memberships", *MARKING_TABLES})


@pytest.mark.parametrize("table", MARKING_TABLES)
async def test_a_version_1_schema_holding_a_marking_table_is_refused_untouched(
    table: str, ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a schema marked at version 1 by an earlier build that still holds a marking table
    statements = (
        MARKER,
        "INSERT INTO ontograph_schema (version) VALUES (1)",
        f"CREATE TABLE {table} (id text)",
    )
    async with schema_holding(ontograph_test_database, tmp_path, *statements) as settings:
        before = await tables(settings)
        database = Database(settings)
        try:
            # When it is verified, and when it is initialized
            with pytest.raises(ForeignSchema) as verified:
                await database.verify_schema()
            with pytest.raises(ForeignSchema) as initialized:
                await database.initialize()
        finally:
            await database.close()

        # Then both refuse with the earlier-build sentence, and the schema is left as it was
        assert str(verified.value) == str(initialized.value) == EARLIER_BUILD
        assert await tables(settings) == before == sorted([table, "ontograph_schema"])


async def test_property_sources_must_name_exactly_the_properties(settings: Settings) -> None:
    # Given P1, whose one property is nationality
    await load_qa_graph(settings)

    # When raw SQL drops its key, adds a key or names an unregistered source
    missing = await refusal(
        settings, "UPDATE ontology_objects SET property_sources = '{}'::jsonb WHERE id = 'P1'"
    )
    extra = await refusal(
        settings,
        "UPDATE ontology_objects SET property_sources = "
        "property_sources || '{\"religion\": \"seed-spf\"}'::jsonb WHERE id = 'P1'",
    )
    unknown = await refusal(
        settings,
        "UPDATE ontology_objects SET property_sources = "
        "'{\"nationality\": \"seed-nowhere\"}'::jsonb WHERE id = 'P1'",
    )

    # Then the trigger refuses each with its sentence, and P1 keeps its sources
    assert (sqlstate(missing), sqlstate(extra), sqlstate(unknown)) == ("23514", "23514", "23503")
    for error in (missing, extra):
        assert "Property sources must name exactly the object's properties" in str(error.orig)
    assert "Property sources must name registered data sources" in str(unknown.orig)
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            [stored] = await rows(connection, OBJECT_ROW, id="P1")
    finally:
        await database.close()
    assert stored["property_sources"] == {"nationality": "seed-ica"}


async def test_an_object_pins_at_most_one_value_per_key(settings: Settings) -> None:
    # Given P1 with an SPF and an ICA nationality
    await load_qa_graph(settings)

    # When raw SQL pins both
    refused = await refusal(
        settings,
        "UPDATE ontology_assertions SET pinned = true "
        "WHERE object_id = 'P1' AND property_name = 'nationality'",
    )

    # Then the one-pin index refuses it
    assert sqlstate(refused) == "23505"


async def test_creating_an_object_records_each_value_as_a_candidate_from_the_cause(
    settings: Settings,
) -> None:
    # Given the person type and the SPF source
    await person_type(settings, "SPF")
    name_id = value_id("P9", "name", "Ada Lim", "seed-spf")
    nationality_id = value_id("P9", "nationality", "Singaporean", "seed-spf")
    database = Database(settings)
    try:
        # When Ada Lim is created by a cause from SPF dated 2026-01-05
        async with database.sessions.begin() as session:
            await create_objects(session, [ADA], SPF_CAUSE)
        async with database.engine.connect() as connection:
            [stored] = await rows(connection, OBJECT_ROW, id="P9")
            candidates = await rows(connection, CANDIDATE_ROWS, id="P9")
        written = await history(database, SPF_CAUSE.id)
        async with database.engine.connect() as connection:
            payloads = {
                (r["kind"], r["record_id"]): r["payload"]
                for r in await rows(connection, HISTORY, cause=SPF_CAUSE.id)
            }
    finally:
        await database.close()

    # Then the object row carries the cause's source for its name and its value
    sources = {"name_source_id": "seed-spf", "property_sources": {"nationality": "seed-spf"}}
    assert (stored["name"], stored["name_source_id"], stored["property_sources"]) == (
        "Ada Lim",
        "seed-spf",
        {"nationality": "seed-spf"},
    )
    assert stored["version"] == 1
    assert stored["payload"] == {**ADA.model_dump(mode="json"), **sources}

    # And each given value became one candidate, with a stable id, the cause's source and date
    # and the time it was recorded
    assert sorted(
        (
            c["id"],
            c["property_name"],
            c["evidence_id"],
            c["data_source_id"],
            c["source_date"],
            c["security_level"],
            c["reference"],
            c["pinned"],
        )
        for c in candidates
    ) == sorted(
        [
            (name_id, "name", None, "seed-spf", date(2026, 1, 5), None, None, False),
            (nationality_id, "nationality", None, "seed-spf", date(2026, 1, 5), None, None, False),
        ]
    )
    for row, (key, value) in zip(
        sorted(candidates, key=lambda c: c["property_name"]),
        (("name", "Ada Lim"), ("nationality", "Singaporean")),
        strict=True,
    ):
        assert row["recorded_at"] is not None
        assert row["payload"] == {
            "id": row["id"],
            "object_id": "P9",
            "property_name": key,
            "value": value,
            "state": "source_assertion",
            "metadata": {},
            "data_source_id": "seed-spf",
            "source_date": "2026-01-05",
            "recorded_at": row["payload"]["recorded_at"],
        }
        assert datetime.fromisoformat(row["payload"]["recorded_at"]) == row["recorded_at"]

    # And each record has one created history row holding its stored payload
    assert sorted(written) == sorted(
        [
            ("object", "P9", 1, "created"),
            ("assertion", name_id, 1, "created"),
            ("assertion", nationality_id, 1, "created"),
        ]
    )
    assert payloads[("object", "P9")] == stored["payload"]
    assert {key[1]: payload for key, payload in payloads.items() if key[0] == "assertion"} == {
        c["id"]: c["payload"] for c in candidates
    }


async def test_the_primary_is_the_pin_then_the_latest_dated_then_the_latest_recorded(
    settings: Settings,
) -> None:
    # Given Ada Lim, created from SPF on 2026-01-05
    await person_type(settings, "SPF", "ICA", "CNB Surveillance")
    database = Database(settings)
    steps: dict[str, tuple[Any, ...]] = {}

    async def primary_after(step: str) -> None:
        async with database.engine.connect() as connection:
            version, value, source = (await connection.execute(PRIMARY, {"id": "P9"})).one()
        rewrites = [(v, op) for kind, _, v, op in await history(database, step) if kind == "object"]
        steps[step] = (version, value, source, rewrites)

    async def add(step: str, candidate: PropertyAssertion) -> None:
        async with database.sessions.begin() as session:
            await add_assertions(session, [candidate], Cause("test", "test", step))
        await primary_after(step)

    try:
        async with database.sessions.begin() as session:
            await create_objects(session, [ADA], SPF_CAUSE)

        # When an older value is added, then a newer-dated one, then one of that same date, then
        # an undated one, each in its own write
        await add(
            "older",
            nationality("P9-cnb-2025", "Malaysian", "seed-cnb-surveillance", date(2025, 1, 1)),
        )
        await add("newer", nationality("P9-ica-march", "Indonesian", "seed-ica", date(2026, 3, 1)))
        await add(
            "same date, recorded later",
            nationality("P9-cnb-march", "Thai", "seed-cnb-surveillance", date(2026, 3, 1)),
        )
        await add("undated", nationality("P9-spf-undated", "British", "seed-spf"))

        # And the oldest value is then pinned
        async with database.sessions.begin() as session:
            await pin_value(session, "P9", "P9-cnb-2025", 3, Cause("test", "test", "pinned"))
        await primary_after("pinned")
    finally:
        await database.close()

    # Then the latest dated value leads, a later-recorded one breaks a tie of dates, an undated
    # one never leads, the pin beats them all, and the object is rewritten only when its
    # primary changes
    assert steps == {
        "older": (1, "Singaporean", "seed-spf", []),
        "newer": (2, "Indonesian", "seed-ica", [(2, "updated")]),
        "same date, recorded later": (3, "Thai", "seed-cnb-surveillance", [(3, "updated")]),
        "undated": (3, "Thai", "seed-cnb-surveillance", []),
        "pinned": (4, "Malaysian", "seed-cnb-surveillance", [(4, "updated")]),
    }


async def test_a_given_value_without_a_source_stays_the_primary(settings: Settings) -> None:
    # Given the shipment type and the manifest that records HL-2 receiving 140 and then 90
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            current = await load_workspace(session, locked=True, ontology=False)
            snapshot = OntologySnapshot(
                object_types=[SHIPMENT], link_types=[], objects=[], assertions=[], links=[]
            )
            await save_workspace_with_ontology(
                session,
                current.model_copy(update={"evidence": [EVIDENCE], "ontology": snapshot}),
                SETUP,
            )
        hl2 = ObjectRecord(
            id="S2", type_id="shipment", name="HL-2", properties={"received_crates": 140}
        )
        outcomes: dict[str, tuple[Any, ...]] = {}
        for given, record in (
            ("without a source", hl2),
            (
                "with its source",
                hl2.model_copy(update={"property_sources": {"received_crates": ROOT_SOURCE}}),
            ),
        ):
            # When S2 is created giving 140, with the undated candidates 140 and 90 supplied
            async with database.sessions() as session:
                await create_objects(session, [record], CAUSE, candidates=ASSERTIONS)
                [stored] = await rows(session, OBJECT_ROW, id="S2")
                candidates = await rows(session, CANDIDATE_ROWS, id="S2")
                await session.rollback()
            outcomes[given] = (
                stored["payload"]["properties"],
                stored["payload"].get("pinned", {}),
                {
                    c["id"]: (c["payload"]["value"], c["pinned"])
                    for c in candidates
                    if c["property_name"] == "received_crates"
                },
            )
    finally:
        await database.close()

    # Then, without a source, the given 140 stays the primary through a pin on its candidate,
    # and no third candidate is made for it
    assert outcomes["without a source"] == (
        {"received_crates": 140},
        {"received_crates": "S2:received:140"},
        {"S2:received:140": (140, True), "S2:received:90": (90, False)},
    )

    # And given with its source, the order decides: the tie of dates and times goes to the
    # greater id, 90, and nothing is pinned
    assert outcomes["with its source"] == (
        {"received_crates": 90},
        {},
        {"S2:received:140": (140, False), "S2:received:90": (90, False)},
    )


async def test_pinning_keeps_the_values_source_and_unpins_the_rest(settings: Settings) -> None:
    # Given Ada Lim from SPF (2026-01-05) with an older ICA nationality
    await person_type(settings, "SPF", "ICA")
    spf = value_id("P9", "nationality", "Singaporean", "seed-spf")
    name_id = value_id("P9", "name", "Ada Lim", "seed-spf")
    ica = nationality("P9-nationality-ica", "Indonesian", "seed-ica", date(2025, 6, 1))
    database = Database(settings)

    async def pins() -> dict[str, bool]:
        async with database.engine.connect() as connection:
            return {c["id"]: c["pinned"] for c in await rows(connection, CANDIDATE_ROWS, id="P9")}

    try:
        async with database.sessions.begin() as session:
            await create_objects(session, [ADA], SPF_CAUSE, candidates=[ica])

        # When the ICA value is pinned, and then SPF's
        async with database.sessions.begin() as session:
            first = await pin_value(session, "P9", ica.id, 1, PIN)
        first_pins = await pins()
        async with database.sessions.begin() as session:
            second = await pin_value(session, "P9", spf, 2, PIN)
        second_pins = await pins()

        # And a pin at a stale version, or of a value that is not the object's, is attempted
        for assertion_id, version in ((ica.id, 2), ("no-such-value", 3)):
            with pytest.raises(StaleRecordError, match=STALE):
                async with database.sessions.begin() as session:
                    await pin_value(session, "P9", assertion_id, version, PIN)
        async with database.engine.connect() as connection:
            [stored] = await rows(connection, OBJECT_ROW, id="P9")
        written = await history(database, PIN.id)
    finally:
        await database.close()

    # Then each pin shows its value with that value's own source, not the pinning cause's
    assert (first.properties, first.property_sources, first.pinned, first.version) == (
        {"nationality": "Indonesian"},
        {"nationality": "seed-ica"},
        {"nationality": ica.id},
        2,
    )
    assert (second.properties, second.property_sources, second.pinned, second.version) == (
        {"nationality": "Singaporean"},
        {"nationality": "seed-spf"},
        {"nationality": spf},
        3,
    )

    # And the pinned column follows: one pin per key, the earlier one released
    assert first_pins == {ica.id: True, spf: False, name_id: False}
    assert second_pins == {ica.id: False, spf: True, name_id: False}

    # And only the object changed, once per pin, and the refused pins changed nothing
    assert written == [("object", "P9", 2, "updated"), ("object", "P9", 3, "updated")]
    assert stored["payload"] == second.model_dump(mode="json")


async def test_replacing_the_same_snapshot_twice_writes_nothing(settings: Settings) -> None:
    # Given the QA graph as stored
    await load_qa_graph(settings)
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            before = list(await connection.scalars(XMINS))

        # When the stored snapshot is read back and saved over itself, twice
        for cause_id in ("again-1", "again-2"):
            async with database.sessions.begin() as session:
                stored = await load_workspace(session, locked=True)
                await save_workspace_with_ontology(session, stored, Cause("test", "test", cause_id))

        async with database.engine.connect() as connection:
            after = list(await connection.scalars(XMINS))
        written = [*await history(database, "again-1"), *await history(database, "again-2")]
    finally:
        await database.close()

    # Then no ontology row was rewritten and no history was recorded
    assert after == before
    assert written == []


async def test_replacing_a_snapshot_inserts_each_new_objects_candidates_once(
    settings: Settings,
) -> None:
    # Given the QA graph as stored
    await load_qa_graph(settings)
    supplied = PropertyAssertion(
        id="P4-nationality-ica",
        object_id="P4",
        property_name="nationality",
        value="Indonesian",
        data_source_id="seed-ica",
    )
    gained = PropertyAssertion(
        id="P2-nationality-ica",
        object_id="P2",
        property_name="nationality",
        value="Thai",
        data_source_id="seed-ica",
        source_date=date(2026, 4, 1),
    )
    newcomer = ObjectRecord(
        id="P4",
        type_id="person",
        name="Dewi Sari",
        properties={"nationality": "Indonesian"},
        property_sources={"nationality": "seed-ica"},
    )
    database = Database(settings)
    try:
        # When a snapshot adds P4, giving ICA's Indonesian with that very candidate supplied, and
        # gives the stored P2 one more candidate
        async with database.sessions.begin() as session:
            stored = await load_workspace(session, locked=True)
            assert stored.ontology is not None
            snapshot = stored.ontology.model_copy(
                update={
                    "objects": [*stored.ontology.objects, newcomer],
                    "assertions": [*stored.ontology.assertions, supplied, gained],
                }
            )
            await save_workspace_with_ontology(
                session,
                stored.model_copy(update={"ontology": snapshot}),
                Cause("test", "test", "replace"),
            )
        async with database.engine.connect() as connection:
            candidates = await rows(connection, CANDIDATE_ROWS, id="P4")
            copies = await connection.scalar(
                text("SELECT count(*) FROM ontology_assertions WHERE id = :id"), {"id": gained.id}
            )
        written = await history(database, "replace")
    finally:
        await database.close()

    # Then P4 has the supplied nationality candidate alone and one materialized name candidate
    name_id = value_id("P4", "name", "Dewi Sari", ROOT_SOURCE)
    assert sorted((c["id"], c["property_name"]) for c in candidates) == sorted(
        [(supplied.id, "nationality"), (name_id, "name")]
    )

    # And P2's new candidate is stored once
    assert copies == 1

    # And each new record has exactly one created history row
    assert sorted((kind, record_id) for kind, record_id, _, op in written if op == "created") == (
        sorted(
            [
                ("object", "P4"),
                ("assertion", supplied.id),
                ("assertion", name_id),
                ("assertion", gained.id),
            ]
        )
    )


async def test_an_approved_proposal_is_stamped_with_the_proposers_team(
    settings: Settings, client_as: Clients, qa_fixture: None
) -> None:
    ana, ben = client_as("ana"), client_as("ben")

    # Given ana's proposal of an organization, citing E1, which her Team reads
    proposed = await propose(ana, "create_object", ORGANIZATION)
    assert proposed["proposer_team_id"] == "T0003"

    # When ben, of the Team above hers, approves it
    await approve(ben, proposed["id"])
    organization = next(
        o for o in (await stored_ontology(settings)).objects if o.name == "Harbour Logistics"
    )

    # And ana proposes a link to it, which ben approves too
    linked = await propose(
        ana, "create_link", {"link_type": "employed_by", "source": "P2", "target": organization.id}
    )
    assert linked["proposer_team_id"] == "T0003"
    await approve(ben, linked["id"])
    ontology = await stored_ontology(settings)
    link_id = linked["changes"]["links"][0]["id"]
    link = next(item for item in ontology.links if item.id == link_id)
    candidates = [c for c in ontology.assertions if c.object_id == organization.id]

    # Then the organization and every value of it come from ana's Team, dated the day she
    # proposed it
    assert organization.name_source_id == "T0003"
    assert set(organization.property_sources.values()) <= {"T0003"}
    assert candidates
    assert {(c.data_source_id, c.source_date) for c in candidates} == {
        ("T0003", proposal_date(proposed))
    }

    # And the link comes from her Team, with the day she proposed it as its source date
    assert link.data_source_id == "T0003"
    assert link.metadata["sourceDate"] == proposal_date(linked).isoformat()

    # And ben's Team is the source of nothing
    assert "T0002" not in await sources_in_use(settings)


async def test_a_proposer_who_loses_her_team_keeps_the_team_recorded_when_she_proposed(
    settings: Settings, client_as: Clients, qa_fixture: None
) -> None:
    # Given ana's proposal of an organization, which records her Team
    proposed = await propose(client_as("ana"), "create_object", ORGANIZATION)
    assert proposed["proposer_team_id"] == "T0003"

    # When ana then loses her Team, and ben approves the proposal
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.revoke_member(session, "ana")
    finally:
        await database.close()
    await approve(client_as("ben"), proposed["id"])

    # Then the approval goes through, and every new value comes from the Team the proposal
    # recorded, not the root Team's source
    ontology = await stored_ontology(settings)
    organization = next(o for o in ontology.objects if o.name == "Harbour Logistics")
    candidates = [c for c in ontology.assertions if c.object_id == organization.id]
    assert organization.name_source_id == "T0003"
    assert candidates
    assert {c.data_source_id for c in candidates} == {"T0003"}

    # And never from the approver's Team or the root Team
    assert not {"T0001", "T0002"} & await sources_in_use(settings)


async def test_a_dataset_revision_is_stamped_with_its_creators_team_and_the_approval_date(
    settings: Settings,
) -> None:
    # Given the person type and a helper investigator, whose Team is the Investigators Team
    await person_type(settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, INVESTIGATOR, "investigator")
            team = await org_fixture.investigators(session)
    finally:
        await database.close()
    assert team is not None and team.id != "T0001"
    app = create_app(
        org_fixture.development_settings(settings, extra={INVESTIGATOR: INVESTIGATOR_BEARER})
    )
    async with app.router.lifespan_context(app), AsyncExitStack() as stack:
        investigator = await stack.enter_async_context(signed_in(app, INVESTIGATOR_BEARER))
        developer = await stack.enter_async_context(
            signed_in(app, settings.development_token.get_secret_value())
        )

        # When the investigator uploads people and previews them
        dataset = accepted(
            await investigator.post(
                "/api/datasets",
                json={
                    "name": "People",
                    "kind": "object",
                    "type_id": "person",
                    "request_id": str(uuid4()),
                },
            )
        )
        base = f"/api/datasets/{dataset['id']}"
        mapping = accepted(
            await investigator.post(
                f"{base}/mappings",
                json={
                    "source_id_field": "id",
                    "display_name_field": "name",
                    "properties": {"country": "country"},
                    "request_id": str(uuid4()),
                },
            )
        )
        upload = accepted(
            await investigator.post(
                f"{base}/uploads",
                params={"filename": "people.csv"},
                content=PEOPLE,
                headers={"Content-Type": "text/csv"},
            )
        )
        version = (accepted(await investigator.get("/api/workspace")))["meta"]["version"]
        queued = accepted(
            await investigator.post(
                f"{base}/previews",
                json={
                    "upload_id": upload["id"],
                    "mapping_version": mapping["version"],
                    "expected_version": version,
                    "request_id": str(uuid4()),
                },
            )
        )
        await run_worker(settings, once=True)
        revision = accepted(await investigator.get(f"{base}/revisions/{queued['id']}"))

        # And local-developer, of the root Team, approves the revision
        before = datetime.now(UTC).date()
        accepted(
            await developer.post(
                f"{base}/revisions/{revision['id']}/approve",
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
        after = datetime.now(UTC).date()

    # Then the upload, its row evidence and every new value come from the investigator's Team
    ontology = await stored_ontology(settings)
    database = Database(settings)
    try:
        async with database.sessions() as session:
            evidence = (await load_workspace(session, ontology=False)).evidence
    finally:
        await database.close()
    assert upload["data_source_id"] == team.id
    assert evidence and {item.data_source_id for item in evidence} == {team.id}
    assert len(ontology.objects) == 2
    assert {o.name_source_id for o in ontology.objects} == {team.id}
    assert {s for o in ontology.objects for s in o.property_sources.values()} == {team.id}
    assert ontology.assertions
    assert {c.data_source_id for c in ontology.assertions} == {team.id}

    # And the values are dated the day of the approval
    assert {c.source_date for c in ontology.assertions} <= {before, after}
    assert all(c.source_date is not None for c in ontology.assertions)

    # And the approver's root Team is the source of nothing
    assert await sources_in_use(settings) == {team.id}


async def test_imports_are_stamped_with_their_seed_sources_and_still_roll_back(
    settings: Settings,
    client: httpx.AsyncClient,
    jade: None,  # noqa: F811
) -> None:
    # Given the bundled seed snapshot, previewed for the empty graph by a reader of every seed
    # source
    approver = org_fixture.APPROVER_HEADERS
    batch = accepted(await client.post("/api/imports/preview"))

    # When an approver approves the import
    approved = accepted(
        await client.post(
            f"/api/imports/{batch['id']}/approve",
            json={
                "expected_version": batch["expected_version"],
                "source_sha256": batch["source_sha256"],
                "acknowledged": True,
            },
            headers=approver,
        )
    )
    imported = await sources_in_use(settings)
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            objects = await connection.scalar(text("SELECT count(*) FROM ontology_objects"))
    finally:
        await database.close()

    # Then every imported value comes from one of the seed sources, and every seed source is used
    assert objects
    assert imported == set(SEED_SOURCE_IDS)

    # And the import still rolls back to the empty graph
    rolled = accepted(
        await client.post(
            f"/api/imports/{batch['id']}/rollback",
            json={
                "expected_version": approved["expected_version"],
                "source_sha256": approved["source_sha256"],
                "acknowledged": True,
            },
            headers=approver,
        )
    )
    assert rolled["status"] == "rolled_back"
    assert await sources_in_use(settings) == set()


def test_every_cause_in_src_is_built_by_stamping() -> None:
    # When src/harbor is searched for Cause( calls
    found = {
        str(path.relative_to(APP / "src" / "harbor"))
        for path in (APP / "src" / "harbor").rglob("*.py")
        if CAUSE_CALL.search(path.read_text(encoding="utf-8"))
    }

    # Then only the writer, which defines it, and stamping build one
    assert "stamping.py" in found
    assert found <= {"ontology_writes.py", "stamping.py"}


async def test_a_backup_round_trips_sources_dates_recorded_times_and_pins(
    settings: Settings, client: httpx.AsyncClient, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given the QA graph (seed sources, a dated ICA value), an SPF value pinned over it, a
    # root-sourced value, its evidence and an upload
    await load_qa_graph(settings)
    spf = value_id("P1", "nationality", "Singaporean", "seed-spf")
    rooted = PropertyAssertion(
        id="P2-nationality-root", object_id="P2", property_name="nationality", value="Bruneian"
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await pin_value(session, "P1", spf, 1, PIN)
        async with database.sessions.begin() as session:
            await add_assertions(session, [rooted], CAUSE)
    finally:
        await database.close()
    dataset = accepted(
        await client.post(
            "/api/datasets",
            json={
                "name": "People",
                "kind": "object",
                "type_id": "person",
                "request_id": str(uuid4()),
            },
        )
    )
    accepted(
        await client.post(
            f"/api/datasets/{dataset['id']}/uploads",
            params={"filename": "people.csv"},
            content=b"id,name\n001,Ada\n",
            headers={"Content-Type": "text/csv"},
        )
    )

    # When it is exported, restored into a fresh schema and exported again
    first, second = tmp_path / "backups" / "first.json", tmp_path / "backups" / "second.json"
    await export_backup(settings, first)
    await import_backup(restore_settings, first)
    await export_backup(restore_settings, second)
    original, restored = read_backup(first), read_backup(second)
    database = Database(restore_settings)
    try:
        async with database.sessions() as session:
            registered = await org_store.list_sources(session)
    finally:
        await database.close()

    # Then the archive carried the sources, dates, recorded times and the pin
    before, after = original.workspaces[0].ontology, restored.workspaces[0].ontology
    assert before is not None and after is not None
    objects = {o.id: o for o in before.objects}
    values = {a.id: a for a in before.assertions}
    assert objects["P1"].pinned == {"nationality": spf}
    assert values["P1-nationality-ica"].source_date == date(2026, 3, 1)
    assert values[rooted.id].data_source_id == "T0001"
    assert all(a.data_source_id and a.recorded_at for a in values.values())
    assert [u.data_source_id for u in original.dataset_uploads] == ["T0001"]

    # And the restore holds them all as they were
    assert {o.id: o for o in after.objects} == objects
    assert {a.id: a for a in after.assertions} == values
    assert {link.id: link for link in after.links} == {link.id: link for link in before.links}
    assert restored.workspaces[0].evidence == original.workspaces[0].evidence
    assert restored.dataset_uploads == original.dataset_uploads
    assert restored.data_sources == original.data_sources

    # And the seed sources are registered again under their labels
    assert {s.id: s.label for s in registered if s.kind == "seed"} == {
        "seed-cnb-surveillance": "CNB Surveillance",
        "seed-ica": "ICA",
        "seed-spf": "SPF",
    }


async def test_a_backup_holding_another_teams_values_restores_with_its_team(
    settings: Settings,
    client_as: Clients,
    qa_fixture: None,
    restore_settings: Settings,
    tmp_path: Path,
) -> None:
    # Given an organization from ana's approved proposal, so its values come from T0003
    proposed = await propose(client_as("ana"), "create_object", ORGANIZATION)
    await approve(client_as("ben"), proposed["id"])

    # When the workspace is exported
    path = tmp_path / "backups" / "teams.json"
    await export_backup(settings, path)

    # Then the export lists the Team source among its data sources
    assert any(
        (source.id, source.kind) == ("T0003", "team") for source in read_backup(path).data_sources
    )

    # When it is restored and exported again
    again = tmp_path / "backups" / "again.json"
    await import_backup(restore_settings, path)
    await export_backup(restore_settings, again)
    original, restored = read_backup(path), read_backup(again)

    # Then the restore holds T0003 and its source, and the organization's values still come
    # from T0003
    assert "T0003" in {team.id for team in restored.teams}
    assert restored.teams == original.teams
    assert restored.data_sources == original.data_sources
    assert restored.workspaces[0].ontology is not None
    [created] = [
        o for o in restored.workspaces[0].ontology.objects if o.name == ORGANIZATION["name"]
    ]
    assert created.name_source_id == "T0003"


async def test_an_archive_below_format_20_restores_with_history_from_the_stored_rows(
    tmp_path: Path, restore_settings: Settings
) -> None:
    # Given a hand-built format 19 archive, whose objects carry no sources and no name candidates
    original = history_backup()
    assert original.version < 20
    source = tmp_path / "original.json"
    rewrite(source, original)

    # When it is restored, and the restore is exported
    await import_backup(restore_settings, source)
    await export_backup(restore_settings, tmp_path / "roundtrip.json")
    database = Database(restore_settings)
    try:
        async with database.engine.connect() as connection:
            versions = await rows(
                connection,
                text("SELECT kind, record_id, version, operation FROM ontology_record_versions"),
            )
            records = await rows(
                connection,
                text(
                    "SELECT 'object' AS kind, id, version FROM ontology_objects UNION ALL "
                    "SELECT 'link', id, version FROM ontology_links UNION ALL "
                    "SELECT 'assertion', id, 1 FROM ontology_assertions"
                ),
            )
            candidates = await rows(
                connection,
                text(
                    "SELECT id, object_id, property_name, payload -> 'value' AS value, "
                    "data_source_id FROM ontology_assertions"
                ),
            )
    finally:
        await database.close()

    # Then the export succeeded, and history holds one restored row per stored record, the
    # materialized name candidates included
    assert {v["operation"] for v in versions} == {"restored"}
    assert sorted((v["kind"], v["record_id"], v["version"]) for v in versions) == sorted(
        (r["kind"], r["id"], r["version"]) for r in records
    )
    assert any(
        c["id"] == value_id(c["object_id"], c["property_name"], c["value"], c["data_source_id"])
        for c in candidates
    )


async def test_a_format_20_archive_whose_values_carry_no_sources_is_refused_before_writing(
    settings: Settings, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given an exported archive with one object, whose name and value sources are then blanked
    # in the workspace and in the object's latest history entry
    await person_type(settings, objects=[ADA])
    exported = tmp_path / "backups" / "stamped.json"
    await export_backup(settings, exported)
    archive = read_backup(exported)
    assert archive.version >= 20
    workspace = archive.workspaces[0]
    assert workspace.ontology is not None
    [record] = workspace.ontology.objects
    bare = record.model_copy(update={"name_source_id": "", "property_sources": {}})
    entries = list(archive.record_versions)
    latest = max(
        index
        for index, entry in enumerate(entries)
        if (entry.kind, entry.record_id) == ("object", record.id)
    )
    entries[latest] = entries[latest].model_copy(update={"payload": bare.model_dump(mode="json")})
    unstamped = archive.model_copy(
        update={
            "workspaces": [
                workspace.model_copy(
                    update={"ontology": workspace.ontology.model_copy(update={"objects": [bare]})}
                )
            ],
            "record_versions": entries,
        }
    )
    source = tmp_path / "backups" / "unstamped.json"
    rewrite(source, unstamped)

    # When it is restored
    with pytest.raises(MaintenanceError) as refused:
        await import_backup(restore_settings, source)

    # Then the restore refuses it before creating anything
    assert str(refused.value) == SOURCE_MISSING
    assert await tables(restore_settings) == []


@pytest.mark.parametrize("field,value", [("name", "Forged Name"), ("age", 999)])
async def test_an_archive_from_before_sources_with_a_forged_value_is_refused_before_writing(
    tmp_path: Path, restore_settings: Settings, field: str, value: str | int
) -> None:
    # Given a hand-built format 19 archive whose first object no longer holds the name or age
    # that its approved dataset revision wrote
    original = history_backup()
    workspace = original.workspaces[0]
    assert original.version < 20 and workspace.ontology is not None
    first, *rest = workspace.ontology.objects
    forged = (
        first.model_copy(update={"name": value})
        if field == "name"
        else first.model_copy(update={"properties": {**first.properties, field: value}})
    )
    assert forged != first
    archive = original.model_copy(
        update={
            "workspaces": [
                workspace.model_copy(
                    update={
                        "ontology": workspace.ontology.model_copy(
                            update={"objects": [forged, *rest]}
                        )
                    }
                )
            ]
        }
    )
    source = tmp_path / "forged.json"
    rewrite(source, archive)

    # When it is restored
    with pytest.raises(MaintenanceError) as refused:
        await import_backup(restore_settings, source)

    # Then the restore refuses it, as before data sources, before creating anything
    assert str(refused.value) == "Approved dataset object is missing or altered"
    assert await tables(restore_settings) == []


async def test_the_mark_and_unmark_actions_are_gone(
    settings: Settings, client: httpx.AsyncClient
) -> None:
    # Given the answer the action registry gives for an action type it does not know
    database = Database(settings)
    try:
        async with database.sessions() as session:
            with pytest.raises(HTTPException) as unknown:
                await action_store.resolve(session, "no_such_action")
    finally:
        await database.close()
    expected = (unknown.value.status_code, {"detail": unknown.value.detail})
    version = (accepted(await client.get("/api/workspace")))["meta"]["version"]

    # When a reviewer proposes either old built-in
    answers = {
        action: await client.post(
            "/api/proposals",
            json={
                "title": "Mark records",
                "action": action,
                "expected_version": version,
                "idempotency_key": str(uuid4()),
                "parameters": {"marking": "secret", "target_kind": "evidence", "target": "E1"},
            },
        )
        for action in ("mark_records", "unmark_records")
    }

    # Then neither is a built-in any more, and both get the unknown action type's answer
    assert not {"mark_records", "unmark_records"} & set(BUILTINS)
    assert {action: (r.status_code, r.json()) for action, r in answers.items()} == dict.fromkeys(
        answers, expected
    )


def name_value(object_id: str, value: str, source: str, dated: date) -> PropertyAssertion:
    return PropertyAssertion(
        id=f"{object_id}-name-{source}-{dated.isoformat()}",
        object_id=object_id,
        property_name=NAME_KEY,
        value=value,
        data_source_id=source,
        source_date=dated,
    )


async def descriptions(settings: Settings) -> dict[str, tuple[str | None, str, str | None]]:
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            found = await rows(connection, DESCRIPTIONS)
    finally:
        await database.close()
    return {r["id"]: (r["description_source_id"], r["description"], r["recorded"]) for r in found}


async def described_history(settings: Settings) -> list[tuple[str, int, str | None]]:
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            found = await rows(connection, DESCRIBED_HISTORY)
    finally:
        await database.close()
    return [(r["record_id"], r["version"], r["source"]) for r in found]


async def two_people(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            current = await load_workspace(session, locked=True)
            assert current.ontology is not None
            people = [
                ObjectRecord(id="PA", type_id="person", name="Pat Ang"),
                ObjectRecord(id="PB", type_id="person", name="Poh Boon"),
            ]
            ontology = current.ontology.model_copy(
                update={
                    "link_types": [*current.ontology.link_types, KNOWS],
                    "objects": [*current.ontology.objects, *people],
                }
            )
            await save_workspace_with_ontology(
                session, current.model_copy(update={"ontology": ontology}), SETUP
            )
    finally:
        await database.close()


async def test_a_description_keeps_the_source_it_was_written_with(settings: Settings) -> None:
    # Given the person type and the ICA and SPF sources
    await person_type(settings, "ICA", "SPF")
    database = Database(settings)
    try:
        # When people are described in one write from the root Team's cause: P9 and P10 with
        # their ICA names (P9 also with an older SPF name), P11 with the SPF source it gives its
        # description, P12 with no name source, P13 with no description
        async with database.sessions.begin() as session:
            await create_objects(
                session,
                [
                    ObjectRecord(
                        id="P9",
                        type_id="person",
                        name="Ada Lim",
                        description="Met at the port",
                        name_source_id="seed-ica",
                    ),
                    ObjectRecord(
                        id="P10",
                        type_id="person",
                        name="Bea Ong",
                        description="Ship's agent",
                        name_source_id="seed-ica",
                    ),
                    ObjectRecord.model_validate(
                        {
                            "id": "P11",
                            "type_id": "person",
                            "name": "Cal Ng",
                            "description": "Crew list",
                            "name_source_id": "seed-ica",
                            "description_source_id": "seed-spf",
                        }
                    ),
                    ObjectRecord(id="P12", type_id="person", name="Dee Ho", description="Pass"),
                    ObjectRecord(id="P13", type_id="person", name="Eve Lau"),
                ],
                SETUP,
                candidates=[
                    name_value("P9", "Ada Lim", "seed-ica", date(2026, 5, 1)),
                    name_value("P9", "Ada L.", "seed-spf", date(2026, 1, 1)),
                    name_value("P10", "Bea Ong", "seed-ica", date(2026, 5, 1)),
                ],
            )
        created = await descriptions(settings)

        # And P9's older SPF name is pinned, and P10 gains a newer SPF name, so both are named
        # by SPF now
        async with database.sessions.begin() as session:
            await pin_value(
                session, "P9", name_value("P9", "Ada L.", "seed-spf", date(2026, 1, 1)).id, 1, PIN
            )
            await add_assertions(
                session, [name_value("P10", "Bea O.", "seed-spf", date(2026, 6, 1))], CAUSE
            )
        renamed = await stored_ontology(settings)
    finally:
        await database.close()

    # Then each description took the source it was written with: the source its name was given,
    # the source it gave itself, or the cause's; and an undescribed object has none
    assert created == {
        "P9": ("seed-ica", "Met at the port", "seed-ica"),
        "P10": ("seed-ica", "Ship's agent", "seed-ica"),
        "P11": ("seed-spf", "Crew list", "seed-spf"),
        "P12": ("T0001", "Pass", "T0001"),
        "P13": (None, "", None),
    }

    # And neither the pin nor the newer name moved it, in the record or in its history
    objects = {o.id: o for o in renamed.objects}
    assert [
        (objects[i].name_source_id, objects[i].description_source_id) for i in ("P9", "P10")
    ] == [
        ("seed-spf", "seed-ica"),
        ("seed-spf", "seed-ica"),
    ]
    assert await descriptions(settings) == created
    assert [entry for entry in await described_history(settings) if entry[0] in {"P9", "P10"}] == [
        ("P9", 1, "seed-ica"),
        ("P10", 1, "seed-ica"),
        ("P9", 2, "seed-ica"),
        ("P10", 2, "seed-ica"),
    ]

    # When the stored graph is written back with P9's description source left blank and P10's
    # description rewritten without a source
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            current = await load_workspace(session, locked=True)
            assert current.ontology is not None
            edited = {
                "P9": objects["P9"].model_copy(update={"description_source_id": ""}),
                "P10": objects["P10"].model_copy(
                    update={"description": "Shipping agent", "description_source_id": ""}
                ),
            }
            ontology = current.ontology.model_copy(
                update={"objects": [edited.get(o.id, o) for o in current.ontology.objects]}
            )
            await save_workspace_with_ontology(
                session, current.model_copy(update={"ontology": ontology}), CAUSE
            )
    finally:
        await database.close()
    rewritten = await descriptions(settings)

    # Then P9 keeps its description's source, and P10's new text takes its name's source
    assert rewritten == {
        **created,
        "P10": ("seed-spf", "Shipping agent", "seed-spf"),
    }

    # And a description never goes without its source, nor a source without its description,
    # and the source must be registered
    without = await refusal(
        settings, "UPDATE ontology_objects SET description_source_id = NULL WHERE id = 'P9'"
    )
    alone = await refusal(
        settings, "UPDATE ontology_objects SET description_source_id = 'T0001' WHERE id = 'P13'"
    )
    unknown = await refusal(
        settings,
        "UPDATE ontology_objects SET description_source_id = 'seed-nowhere' WHERE id = 'P9'",
    )
    assert (sqlstate(without), sqlstate(alone), sqlstate(unknown)) == ("23514", "23514", "23503")
    assert await descriptions(settings) == rewritten


async def renamed_corp(settings: Settings) -> None:
    await load_qa_graph(settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await create_objects(
                session,
                [
                    ObjectRecord(
                        id="O9",
                        type_id="organization",
                        name="Quiet Secret Corp",
                        description="Quiet description",
                        name_source_id="seed-ica",
                    )
                ],
                CAUSE,
                candidates=[name_value("O9", "Quiet Secret Corp", "seed-ica", date(2026, 5, 1))],
            )
        async with database.sessions.begin() as session:
            await add_assertions(
                session,
                [name_value("O9", "Quiet Renamed Corp", "seed-spf", date(2026, 6, 1))],
                CAUSE,
            )
    finally:
        await database.close()


async def test_a_backup_keeps_each_descriptions_source_and_refuses_one_without(
    settings: Settings, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given the QA graph and O9, named and described by ICA, whose newer SPF name is its primary
    await renamed_corp(settings)

    # When the workspace is exported
    first, second = tmp_path / "backups" / "first.json", tmp_path / "backups" / "second.json"
    await export_backup(settings, first)
    archive = read_backup(first)
    workspace = archive.workspaces[0]
    assert workspace.ontology is not None
    exported = next(o for o in workspace.ontology.objects if o.id == "O9")
    entries = [e for e in archive.record_versions if (e.kind, e.record_id) == ("object", "O9")]

    # Then the archive carries the description's source on the record and in its history
    assert (exported.name_source_id, exported.description_source_id) == ("seed-spf", "seed-ica")
    assert [e.payload and e.payload.get("description_source_id") for e in entries] == [
        "seed-ica",
        "seed-ica",
    ]

    # When a copy whose description lost its source, in the workspace and in its latest history
    # entry, is restored
    bare = exported.model_copy(update={"description_source_id": ""})
    versions = list(archive.record_versions)
    latest = versions.index(entries[-1])
    versions[latest] = entries[-1].model_copy(update={"payload": bare.model_dump(mode="json")})
    unstamped = archive.model_copy(
        update={
            "workspaces": [
                workspace.model_copy(
                    update={
                        "ontology": workspace.ontology.model_copy(
                            update={
                                "objects": [
                                    bare if o.id == "O9" else o for o in workspace.ontology.objects
                                ]
                            }
                        )
                    }
                )
            ],
            "record_versions": versions,
        }
    )
    source = tmp_path / "backups" / "unstamped.json"
    rewrite(source, unstamped)
    with pytest.raises(MaintenanceError) as refused:
        await import_backup(restore_settings, source)

    # Then it is refused before anything is created
    assert str(refused.value) == SOURCE_MISSING
    assert await tables(restore_settings) == []

    # When the export itself is restored and exported again
    await import_backup(restore_settings, first)
    await export_backup(restore_settings, second)
    again = read_backup(second)
    assert again.workspaces[0].ontology is not None

    # Then the restore holds the description's source as exported, in the record, its column
    # and its history
    assert next(o for o in again.workspaces[0].ontology.objects if o.id == "O9") == exported
    assert [
        e.payload for e in again.record_versions if (e.kind, e.record_id) == ("object", "O9")
    ] == [e.payload for e in entries]
    assert (await descriptions(restore_settings))["O9"] == (
        "seed-ica",
        "Quiet description",
        "seed-ica",
    )


@pytest.mark.parametrize("damage", sorted(DAMAGED_HISTORY))
async def test_an_archive_whose_older_history_lost_its_sources_is_refused_before_writing(
    settings: Settings, restore_settings: Settings, tmp_path: Path, damage: str
) -> None:
    # Given the QA graph and O9, first named by ICA, then by a newer SPF name, exported
    await renamed_corp(settings)
    path = tmp_path / "backups" / "renamed.json"
    await export_backup(settings, path)
    archive = read_backup(path)

    # And a copy in which only O9's first recorded version, not its latest, lost its sources or
    # holds them in a shape no writer records
    updates, removed, refusal = DAMAGED_HISTORY[damage]
    versions = list(archive.record_versions)
    first = next(i for i, e in enumerate(versions) if (e.kind, e.record_id) == ("object", "O9"))
    recorded = versions[first].payload or {}
    assert (recorded["name"], recorded["name_source_id"]) == ("Quiet Secret Corp", "seed-ica")
    payload = {key: value for key, value in recorded.items() if key not in removed} | updates
    versions[first] = versions[first].model_copy(update={"payload": payload})
    source = tmp_path / "backups" / "damaged.json"
    rewrite(source, archive.model_copy(update={"record_versions": versions}))

    # When it is restored
    with pytest.raises(MaintenanceError) as refused:
        await import_backup(restore_settings, source)

    # Then it is refused before anything is created
    assert str(refused.value) == refusal
    assert await tables(restore_settings) == []


async def quiet_renamed(settings: Settings) -> None:
    await load_qa_graph(settings)
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await create_objects(
                session,
                [
                    ObjectRecord(
                        id="Q7",
                        type_id="organization",
                        name="Quiet Public Name",
                        description=QUIET_WORDS,
                        name_source_id="seed-spf",
                        description_source_id="seed-ica",
                    )
                ],
                CAUSE,
                candidates=[name_value("Q7", "Quiet Public Name", "seed-spf", date(2026, 1, 1))],
            )
        async with database.sessions.begin() as session:
            await add_assertions(
                session,
                [name_value("Q7", "Quiet Renamed Corp", "seed-spf", date(2026, 6, 1))],
                CAUSE,
            )
    finally:
        await database.close()


async def test_an_older_version_that_lost_only_its_descriptions_source_is_refused_before_writing(
    settings: Settings, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given the QA graph and Q7, named by SPF and described by ICA, then renamed by a newer SPF
    # name, exported
    await quiet_renamed(settings)
    path = tmp_path / "backups" / "quiet.json"
    await export_backup(settings, path)
    archive = read_backup(path)
    versions = list(archive.record_versions)
    first = next(i for i, e in enumerate(versions) if (e.kind, e.record_id) == ("object", "Q7"))
    recorded = versions[first].payload or {}
    assert (recorded["name"], recorded["description"]) == ("Quiet Public Name", QUIET_WORDS)

    # And a copy in which only that first version lost its description's source, so it names
    # only SPF, and a reader of SPF who does not read ICA would read its description
    damaged = {key: value for key, value in recorded.items() if key != "description_source_id"}
    assert (
        SPF_READER.allows(payload_sources(recorded)),
        SPF_READER.allows(payload_sources(damaged)),
    ) == (False, True)
    versions[first] = versions[first].model_copy(update={"payload": damaged})
    source = tmp_path / "backups" / "damaged.json"
    rewrite(source, archive.model_copy(update={"record_versions": versions}))

    # When it is restored
    with pytest.raises(MaintenanceError) as refused:
        await import_backup(restore_settings, source)

    # Then it is refused before anything is created
    assert str(refused.value) == SOURCE_MISSING
    assert await tables(restore_settings) == []


def described_person(described: str) -> ObjectRecord:
    return ObjectRecord(
        id="P-NOTE",
        type_id="person",
        name="Noted Person",
        description="From a paper file",
        description_source_id=described,
    )


async def test_an_unlisted_description_source_in_an_archive_from_before_sources_is_refused(
    tmp_path: Path, restore_settings: Settings
) -> None:
    # Given a hand-built format 19 archive holding one more person, whose description names a
    # source the archive does not list
    original = history_backup()
    workspace = original.workspaces[0]
    assert original.version < 20 and workspace.ontology is not None
    noted = described_person("seed-nowhere")
    archive = original.model_copy(
        update={
            "workspaces": [
                workspace.model_copy(
                    update={
                        "ontology": workspace.ontology.model_copy(
                            update={"objects": [*workspace.ontology.objects, noted]}
                        )
                    }
                )
            ]
        }
    )
    source = tmp_path / "noted.json"
    rewrite(source, archive)

    # When it is restored
    with pytest.raises(MaintenanceError) as refused:
        await import_backup(restore_settings, source)

    # Then it is refused before anything is created, as a name from that source would be
    assert str(refused.value) == SOURCE_MISSING
    assert await tables(restore_settings) == []


async def test_a_team_description_source_in_an_archive_from_before_sources_restores_with_its_team(
    tmp_path: Path, restore_settings: Settings
) -> None:
    # Given a hand-built format 19 archive holding one more person, whose description names the
    # source of T0004, a Team the archive backs up
    original = history_backup()
    workspace = original.workspaces[0]
    assert original.version < 20 and workspace.ontology is not None
    archive = original.model_copy(
        update={
            "workspaces": [
                workspace.model_copy(
                    update={
                        "ontology": workspace.ontology.model_copy(
                            update={
                                "objects": [*workspace.ontology.objects, described_person("T0004")]
                            }
                        )
                    }
                )
            ],
            "teams": [*original.teams, FINANCIAL_CRIME_TEAM],
            "data_sources": [*original.data_sources, FINANCIAL_CRIME],
        }
    )
    source = tmp_path / "noted.json"
    rewrite(source, archive)

    # When it is restored and exported
    await import_backup(restore_settings, source)
    await export_backup(restore_settings, tmp_path / "roundtrip.json")
    restored = read_backup(tmp_path / "roundtrip.json")
    assert restored.workspaces[0].ontology is not None
    record = next(o for o in restored.workspaces[0].ontology.objects if o.id == "P-NOTE")

    # Then T0004 and its source are restored, and the description keeps T0004's source
    assert FINANCIAL_CRIME_TEAM in restored.teams
    assert FINANCIAL_CRIME in restored.data_sources
    assert (record.description, record.description_source_id) == ("From a paper file", "T0004")


async def test_a_description_from_before_sources_takes_its_restored_names_source(
    tmp_path: Path, restore_settings: Settings
) -> None:
    # Given a hand-built format 19 archive holding one more person, described, with no sources
    original = history_backup()
    workspace = original.workspaces[0]
    assert original.version < 20 and workspace.ontology is not None
    noted = ObjectRecord(
        id="P-NOTE", type_id="person", name="Noted Person", description="From a paper file"
    )
    archive = original.model_copy(
        update={
            "workspaces": [
                workspace.model_copy(
                    update={
                        "ontology": workspace.ontology.model_copy(
                            update={"objects": [*workspace.ontology.objects, noted]}
                        )
                    }
                )
            ]
        }
    )
    source = tmp_path / "noted.json"
    rewrite(source, archive)

    # When it is restored and exported
    await import_backup(restore_settings, source)
    await export_backup(restore_settings, tmp_path / "roundtrip.json")
    restored = read_backup(tmp_path / "roundtrip.json")
    assert restored.workspaces[0].ontology is not None
    record = next(o for o in restored.workspaces[0].ontology.objects if o.id == "P-NOTE")

    # Then its description takes the source its restored name took, the root Team's
    assert (record.description, record.name_source_id, record.description_source_id) == (
        "From a paper file",
        "T0001",
        "T0001",
    )

    # And its restored history row says so
    assert [
        entry.payload and entry.payload.get("description_source_id")
        for entry in restored.record_versions
        if (entry.kind, entry.record_id) == ("object", "P-NOTE")
    ] == ["T0001"]


async def test_a_team_source_left_only_in_history_is_registered_after_a_restore(
    settings: Settings,
    client_as: Clients,
    qa_fixture: None,
    restore_settings: Settings,
    tmp_path: Path,
) -> None:
    gil, cara = client_as("gil"), client_as("cara")

    # Given two people of the root Team's source, and gil's link between them, which cara
    # approves, so the link comes from gil's Team T0005
    await two_people(settings)
    linked = await propose(
        gil, "create_link", {"link_type": "knows", "source": "PA", "target": "PB"}
    )
    await approve(cara, linked["id"])
    link_id = linked["changes"]["links"][0]["id"]

    # And gil's retirement of the link, which cara approves, so only history holds T0005's value
    retired = await propose(gil, "retire_link", {"link": link_id, "reason": "Wrong pair"})
    await approve(cara, retired["id"])
    assert "T0005" not in await sources_in_use(settings)

    # And T0001 no longer reads T0005, so cara's history of PA leaves the link out
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.revoke_source(session, "T0001", "T0005")
    finally:
        await database.close()
    seen = accepted(await cara.get("/api/objects/PA/history"))
    assert {version["kind"] for version in seen} == {"object", "assertion"}
    assert link_id not in json.dumps(seen)

    # When the workspace is exported
    path = tmp_path / "backups" / "history.json"
    await export_backup(settings, path)
    archive = read_backup(path)
    assert ("T0005", "team") in {(s.id, s.kind) for s in archive.data_sources}

    # Then a copy that no longer lists T0005's source is refused before anything is created,
    # as every backed-up Team needs its source
    unlisted = tmp_path / "backups" / "unlisted.json"
    rewrite(
        unlisted,
        archive.model_copy(
            update={"data_sources": [s for s in archive.data_sources if s.id != "T0005"]}
        ),
    )
    with pytest.raises(MaintenanceError) as missing:
        await import_backup(restore_settings, unlisted)
    assert str(missing.value) == SOURCES_MALFORMED
    assert await tables(restore_settings) == []

    # When the export itself is restored
    await import_backup(restore_settings, path)
    restored = Database(restore_settings)
    try:
        async with restored.engine.connect() as connection:
            cited = set(await connection.scalars(HISTORY_SOURCES))
            registered = set(await connection.scalars(text("SELECT id FROM data_sources")))
            teams = set(await connection.scalars(text("SELECT id FROM teams")))
    finally:
        await restored.close()

    # Then T0005 is restored with its source, and every source its history cites is registered
    assert "T0005" in cited
    assert "T0005" in teams
    assert cited <= registered


async def test_after_a_restore_every_source_its_history_cites_is_registered(
    settings: Settings, restore_settings: Settings, tmp_path: Path
) -> None:
    # Given P9 from the root Team's source, and P10 from a registered agency, deleted since, so
    # only history holds that agency's source
    await person_type(settings, "Retired Agency", objects=[ADA])
    retired = ObjectRecord(
        id="P10", type_id="person", name="Bea Ong", properties={"nationality": "Freedonian"}
    )
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await create_objects(
                session, [retired], Cause("test", "setup", "retired", "seed-retired-agency")
            )
        async with database.sessions.begin() as session:
            await delete_records(session, "object", ["P10"], CAUSE)
    finally:
        await database.close()
    assert "seed-retired-agency" not in await sources_in_use(settings)

    # When the workspace is exported
    path = tmp_path / "backups" / "retired.json"
    await export_backup(settings, path)
    archive = read_backup(path)

    # Then a copy that leaves the agency out of its data sources is refused before writing
    unlisted = tmp_path / "backups" / "unlisted.json"
    rewrite(
        unlisted,
        archive.model_copy(
            update={
                "data_sources": [s for s in archive.data_sources if s.id != "seed-retired-agency"],
                "team_source_access": [
                    g for g in archive.team_source_access if g.source_id != "seed-retired-agency"
                ],
            }
        ),
    )
    with pytest.raises(MaintenanceError) as missing:
        await import_backup(restore_settings, unlisted)
    assert str(missing.value) == SOURCE_MISSING
    assert await tables(restore_settings) == []

    # When the export itself is restored
    await import_backup(restore_settings, path)
    restored = Database(restore_settings)
    try:
        async with restored.engine.connect() as connection:
            cited = set(await connection.scalars(HISTORY_SOURCES))
            registered = set(await connection.scalars(text("SELECT id FROM data_sources")))
    finally:
        await restored.close()

    # Then every source its history cites is registered, the agency's included
    assert "seed-retired-agency" in cited
    assert cited <= registered
