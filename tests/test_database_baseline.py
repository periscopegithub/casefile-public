from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Final, NamedTuple
from uuid import uuid4

import pytest
from sqlalchemy import Executable, delete, func, select, table, text, update
from sqlalchemy.exc import DBAPIError

from harbor.config import Settings
from harbor.database import Database, ForeignSchema, JobRow

pytestmark = pytest.mark.anyio

EARLIER_BUILD: Final = (
    "This schema was created by an earlier overhaul build; drop it and run harbor init again."
)
MARKER: Final = (
    "CREATE TABLE ontograph_schema "
    "(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
)
MARKER_ZERO: Final = "INSERT INTO ontograph_schema (version) VALUES (0)"
CASES: Final = "CREATE TABLE cases (id text PRIMARY KEY, workspace_json text NOT NULL)"
RELATIONS: Final = (
    "SELECT c.relname FROM pg_catalog.pg_class c "
    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = :schema "
    "AND c.relkind IN ('r', 'p', 'f', 'v', 'm', 'S', 'c') ORDER BY 1"
)
MARKER_ROWS: Final = "SELECT version, applied_at IS NOT NULL FROM ontograph_schema ORDER BY version"
CASEFILE_GONE: Final = (
    "SELECT to_regclass(quote_ident(:schema) || '.schema_versions') IS NULL, "
    "to_regclass(quote_ident(:schema) || '.cases') IS NULL"
)
WORKSPACE_COLUMNS: Final = (
    "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
    "WHERE table_schema = :schema AND table_name = 'workspace_meta'"
)
WORKSPACE_META: Final = {
    "id": ("smallint", "NO", "1"),
    "title": ("text", "NO", None),
    "description": ("text", "NO", "''::text"),
    "synthetic": ("boolean", "NO", "true"),
    "version": ("integer", "NO", "1"),
    "workspace_json": ("text", "NO", None),
}
SECOND_WORKSPACE: Final = (
    "INSERT INTO workspace_meta (id, title, workspace_json) VALUES (2, 't', '{}')"
)
SECOND_HEAD: Final = (
    "INSERT INTO change_heads (id, seq, epoch, cipher_key) VALUES (2, 0, 'epoch', 'key')"
)
KEY_COLUMNS: Final = (
    "SELECT table_name, column_name, column_default, is_identity "
    "FROM information_schema.columns WHERE table_schema = :schema "
    "AND (table_name, column_name) IN (('change_sets', 'seq'), ('ontograph_schema', 'version'), "
    "('change_heads', 'id'), ('workspace_meta', 'id'))"
)
FUNCTIONS: Final = (
    "harbor_cipher_key()",
    "harbor_next_change(text,text,text,text,jsonb)",
    "harbor_stamp_history()",
    "harbor_stamp_job()",
    "refuse_type_version_change()",
    "refuse_record_version_change()",
    "refuse_action_type_change()",
    "refuse_trigger_history_change()",
    "refuse_admin_event_change()",
    "harbor_check_property_sources()",
)
CASE_NEXT_CHANGE: Final = "harbor_next_change(text,text,text,text,text,jsonb)"
FUNCTION_EXISTS: Final = (
    "SELECT to_regprocedure(quote_ident(:schema) || '.' || CAST(:signature AS text)) IS NOT NULL"
)
TRIGGER_NAMES: Final = (
    "SELECT c.relname, t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
    "JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = :schema AND NOT t.tgisinternal"
)
TYPE_TABLES: Final = (
    "ontology_object_types",
    "ontology_link_types",
    "ontology_value_types",
    "ontology_interfaces",
)
TRIGGERS: Final = {
    *(
        (name, trigger)
        for name in TYPE_TABLES
        for trigger in ("type_versions_immutable", "type_versions_not_truncated")
    ),
    ("ontology_record_versions", "record_versions_immutable"),
    ("ontology_record_versions", "record_versions_not_truncated"),
    ("ontology_record_versions", "record_versions_change_set"),
    *(
        (name, trigger)
        for name in ("action_type_versions", "action_type_activations")
        for trigger in ("action_types_immutable", "action_types_not_truncated")
    ),
    *(
        (name, trigger)
        for name in ("trigger_versions", "trigger_activations")
        for trigger in ("trigger_history_immutable", "trigger_history_not_truncated")
    ),
    ("jobs", "jobs_change_set_created"),
    ("jobs", "jobs_change_set_status"),
    ("admin_events", "admin_events_immutable"),
    ("admin_events", "admin_events_not_truncated"),
    ("ontology_objects", "ontology_objects_property_sources"),
}
PRIVATE_KINDS: Final = ("chat", "investigate", "admin_test")
CHANGE_SETS: Final = "SELECT topics, refs FROM change_sets ORDER BY seq"
HEAD_SEQ: Final = "SELECT seq FROM change_heads"
NEXT_CHANGE: Final = "SELECT harbor_next_change(:topic, 'a', 'k', 'i', NULL)"
TYPE_VERSIONS: Final = "Type versions are immutable; create a new version"
HISTORY: Final = "History rows are immutable"
ACTION_TYPES: Final = "Action type history is immutable"
TRIGGER_HISTORY: Final = "Trigger history is immutable"
ADMIN_EVENTS: Final = "Admin events are append-only"


class Guarded(NamedTuple):
    sentence: str
    row: str
    change: str


GUARDED: Final = {
    "ontology_object_types": Guarded(
        TYPE_VERSIONS,
        "INSERT INTO ontology_object_types (id, version, payload) VALUES ('person', 1, '{}')",
        "UPDATE ontology_object_types SET payload = '[]'",
    ),
    "ontology_link_types": Guarded(
        TYPE_VERSIONS,
        "INSERT INTO ontology_link_types (id, version, payload) VALUES ('owns', 1, '{}')",
        "UPDATE ontology_link_types SET payload = '[]'",
    ),
    "ontology_value_types": Guarded(
        TYPE_VERSIONS,
        "INSERT INTO ontology_value_types (id, version, payload) VALUES ('amount', 1, '{}')",
        "UPDATE ontology_value_types SET payload = '[]'",
    ),
    "ontology_interfaces": Guarded(
        TYPE_VERSIONS,
        "INSERT INTO ontology_interfaces (id, version, payload) VALUES ('named', 1, '{}')",
        "UPDATE ontology_interfaces SET payload = '[]'",
    ),
    "ontology_record_versions": Guarded(
        HISTORY,
        "INSERT INTO ontology_record_versions (kind, record_id, version, operation, payload, "
        "actor, cause_kind, cause_id) "
        "VALUES ('object', 'person-1', 1, 'created', '{}', 'tester', 'test', 'baseline')",
        "UPDATE ontology_record_versions SET actor = 'someone else'",
    ),
    "action_type_versions": Guarded(
        ACTION_TYPES,
        "INSERT INTO action_type_versions (id, version, request_id, payload, created_by) "
        "VALUES ('flag', 1, 'request-1', '{}', 'tester')",
        "UPDATE action_type_versions SET created_by = 'someone else'",
    ),
    "action_type_activations": Guarded(
        ACTION_TYPES,
        "INSERT INTO action_type_activations (action_type_id, request_id, version, actor) "
        "VALUES ('flag', 'request-1', 1, 'tester')",
        "UPDATE action_type_activations SET actor = 'someone else'",
    ),
    "trigger_versions": Guarded(
        TRIGGER_HISTORY,
        "INSERT INTO trigger_versions (id, version, request_id, payload, created_by) "
        "VALUES ('watch', 1, 'request-1', '{}', 'tester')",
        "UPDATE trigger_versions SET created_by = 'someone else'",
    ),
    "trigger_activations": Guarded(
        TRIGGER_HISTORY,
        "INSERT INTO trigger_activations (trigger_id, request_id, version, actor) "
        "VALUES ('watch', 'request-1', 1, 'tester')",
        "UPDATE trigger_activations SET actor = 'someone else'",
    ),
    "admin_events": Guarded(
        ADMIN_EVENTS,
        "INSERT INTO admin_events (actor, kind, target) VALUES ('tester', 'team.created', 'T0099')",
        "UPDATE admin_events SET actor = 'someone else'",
    ),
}
FUNCTION_NAMES: Final = tuple(signature.partition("(")[0] for signature in FUNCTIONS)
SNAPSHOTS: Final = (
    "SELECT version, applied_at FROM ontograph_schema ORDER BY version",
    "SELECT id, seq, epoch, cipher_key FROM change_heads ORDER BY id",
    "SELECT p.proname, pg_get_functiondef(p.oid) FROM pg_proc p "
    "JOIN pg_namespace n ON n.oid = p.pronamespace "
    "WHERE n.nspname = :schema AND p.proname = ANY(:names) ORDER BY 1, 2",
    "SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid) FROM pg_trigger t "
    "JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace "
    "WHERE n.nspname = :schema AND NOT t.tgisinternal ORDER BY 1, 2",
    "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = :schema "
    "ORDER BY 1, 2",
    "SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid) "
    "FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
    "WHERE n.nspname = :schema ORDER BY 1, 2",
    "SELECT * FROM information_schema.columns WHERE table_schema = :schema "
    "ORDER BY table_name, ordinal_position",
)


@asynccontextmanager
async def schema_holding(url: str, data_dir: Path, *statements: str) -> AsyncIterator[Settings]:
    settings = Settings(
        database_url=url, database_schema="test_ontograph_" + uuid4().hex, data_dir=data_dir
    )
    schema = settings.database_schema
    admin = Database(Settings(database_url=url))
    try:
        async with admin.engine.begin() as connection:
            await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
            await connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            for statement in statements:
                await connection.execute(text(statement))
        yield settings
    finally:
        async with admin.engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        await admin.close()


@pytest.fixture
async def fresh(ontograph_test_database: str, tmp_path: Path) -> AsyncIterator[Database]:
    async with schema_holding(ontograph_test_database, tmp_path) as settings:
        database = Database(settings)
        try:
            await database.initialize()
            yield database
        finally:
            await database.close()


async def relations(settings: Settings) -> list[str]:
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            names = await connection.scalars(text(RELATIONS), {"schema": settings.database_schema})
            return list(names)
    finally:
        await database.close()


async def refusal(database: Database, statement: Executable) -> DBAPIError:
    with pytest.raises(DBAPIError) as refused:
        async with database.engine.begin() as connection:
            await connection.execute(statement)
    return refused.value


def sqlstate(error: DBAPIError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


async def change_sets(database: Database) -> list[tuple[object, object]]:
    async with database.engine.connect() as connection:
        rows = await connection.execute(text(CHANGE_SETS))
        return [(row.topics, row.refs) for row in rows]


async def snapshot(database: Database) -> list[list[tuple[object, ...]]]:
    parameters = {"schema": database.schema, "names": list(FUNCTION_NAMES)}
    async with database.engine.connect() as connection:
        return [
            [tuple(row) for row in await connection.execute(text(query), parameters)]
            for query in SNAPSHOTS
        ]


async def test_a_fresh_schema_carries_marker_one_and_no_casefile_tables(fresh: Database) -> None:
    # Given a schema that initialize has just built
    schema = {"schema": fresh.schema}

    # When its marker, Casefile's table names and workspace_meta's columns are read
    async with fresh.engine.connect() as connection:
        marker = (await connection.execute(text(MARKER_ROWS))).all()
        casefile_gone = (await connection.execute(text(CASEFILE_GONE), schema)).one()
        columns = (await connection.execute(text(WORKSPACE_COLUMNS), schema)).all()

    # Then it is marked at version 1 alone, holds neither schema_versions nor cases, and
    # workspace_meta has exactly its planned columns
    assert [tuple(row) for row in marker] == [(1, True)]
    assert tuple(casefile_gone) == (True, True)
    assert {name: tuple(shape) for name, *shape in columns} == WORKSPACE_META

    # And workspace_meta has no row: harbor init makes it, not the baseline
    async with fresh.engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM workspace_meta")) == 0


async def test_singletons_refuse_a_second_row(fresh: Database) -> None:
    # Given a fresh schema, whose baseline seeded change head 1
    # When a second workspace row and a second change head are inserted
    workspace = await refusal(fresh, text(SECOND_WORKSPACE))
    head = await refusal(fresh, text(SECOND_HEAD))

    # Then each singleton's check refuses its row, and head 1 stays alone at seq 0
    assert (sqlstate(workspace), sqlstate(head)) == ("23514", "23514")
    assert "workspace_meta_singleton" in str(workspace.orig)
    assert "change_heads_singleton" in str(head.orig)
    async with fresh.engine.connect() as connection:
        heads = (await connection.execute(text("SELECT id, seq FROM change_heads"))).all()
    assert [tuple(row) for row in heads] == [(1, 0)]


async def test_no_serial_defaults_hide_in_single_column_keys(fresh: Database) -> None:
    # Given a fresh schema
    # When the defaults of its single-column integer keys are read
    async with fresh.engine.connect() as connection:
        rows = (await connection.execute(text(KEY_COLUMNS), {"schema": fresh.schema})).all()

    # Then no sequence or identity numbers them, and the two singletons default to 1
    assert {(name, column): (default, identity) for name, column, default, identity in rows} == {
        ("change_sets", "seq"): (None, "NO"),
        ("ontograph_schema", "version"): (None, "NO"),
        ("change_heads", "id"): ("1", "NO"),
        ("workspace_meta", "id"): ("1", "NO"),
    }


async def test_the_baseline_functions_exist_with_their_new_signatures(fresh: Database) -> None:
    # Given a fresh schema
    # When its functions are looked up by signature (a subset: an extension may add its own)
    async with fresh.engine.connect() as connection:
        found = {
            signature: await connection.scalar(
                text(FUNCTION_EXISTS), {"schema": fresh.schema, "signature": signature}
            )
            for signature in (*FUNCTIONS, CASE_NEXT_CHANGE)
        }

    # Then the ten baseline functions are there, and harbor_next_change has no case argument
    assert found == {**dict.fromkeys(FUNCTIONS, True), CASE_NEXT_CHANGE: False}


async def test_the_twenty_four_triggers_are_installed(fresh: Database) -> None:
    # Given a fresh schema
    # When its own triggers are listed
    async with fresh.engine.connect() as connection:
        rows = (await connection.execute(text(TRIGGER_NAMES), {"schema": fresh.schema})).all()

    # Then they are exactly the twenty-four the baseline installs
    assert len(TRIGGERS) == 24
    assert {(name, trigger) for name, trigger in rows} == TRIGGERS


async def test_private_jobs_make_no_change_sets_and_public_jobs_do(fresh: Database) -> None:
    # Given chat, investigate and admin-test jobs, queued and then completed
    async with fresh.sessions.begin() as session:
        session.add_all(
            JobRow(id=f"job-{kind}", user_id="local-developer", kind=kind) for kind in PRIVATE_KINDS
        )
    async with fresh.sessions.begin() as session:
        await session.execute(update(JobRow).values(status="completed"))
    private = await change_sets(fresh)

    # When a dataset preview job is queued, then claimed, then completed, each in a transaction
    async with fresh.sessions.begin() as session:
        session.add(JobRow(id="j1", user_id="local-developer", kind="dataset_preview"))
    queued = await change_sets(fresh)
    async with fresh.sessions.begin() as session:
        await session.execute(update(JobRow).where(JobRow.id == "j1").values(status="running"))
    running = await change_sets(fresh)
    async with fresh.sessions.begin() as session:
        await session.execute(update(JobRow).where(JobRow.id == "j1").values(status="completed"))
    completed = await change_sets(fresh)

    # Then the private jobs made no change set, and the public one made one when it was created
    # and one when it completed, but none when it started running
    job = (["jobs"], {"jobs": ["j1"]})
    assert private == []
    assert queued == running == [job]
    assert completed == [job, job]


async def test_change_numbers_are_global_and_one_per_transaction(fresh: Database) -> None:
    # Given a fresh schema without a workspace_meta row, and one session for two transactions
    async with fresh.engine.connect() as connection:
        # When one transaction asks for a change number three times, under two topics
        async with connection.begin():
            start = await connection.scalar(text(HEAD_SEQ))
            numbers = [
                await connection.scalar(text(NEXT_CHANGE), {"topic": topic})
                for topic in ("workspace", "workspace", "records")
            ]
            topics = await connection.scalar(
                text("SELECT topics FROM change_sets WHERE seq = :seq"), {"seq": numbers[0]}
            )
            head = await connection.scalar(text(HEAD_SEQ))
        # And the next transaction in the same session asks once
        async with connection.begin():
            following = await connection.scalar(text(NEXT_CHANGE), {"topic": "workspace"})

    # Then the first transaction got one number for one set holding both topics, the head moved
    # by one, and the next transaction got the number after it
    assert start == 0
    assert numbers == [1, 1, 1]
    assert topics == ["workspace", "records"]
    assert head == 1
    assert following == 2


@pytest.mark.parametrize("name", GUARDED)
async def test_guarded_tables_refuse_update_delete_and_truncate(fresh: Database, name: str) -> None:
    # Given one row in a guarded table
    guarded = GUARDED[name]
    async with fresh.engine.begin() as connection:
        await connection.execute(text(guarded.row))

    # When it is updated, deleted and truncated, each in a transaction of its own
    statements = (text(guarded.change), delete(table(name)), text(f'TRUNCATE "{name}" CASCADE'))
    refusals = [await refusal(fresh, statement) for statement in statements]

    # Then each is refused as an integrity violation with the table's sentence, and the row stays
    assert [sqlstate(error) for error in refusals] == ["23000", "23000", "23000"]
    assert all(guarded.sentence in str(error.orig) for error in refusals), refusals
    async with fresh.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(table(name))) == 1


async def test_initializing_twice_changes_nothing(fresh: Database) -> None:
    # Given a fresh schema and a snapshot of what initializing made
    before = await snapshot(fresh)

    # When it is initialized again
    await fresh.initialize()

    # Then the marker, the change head, every definition and every column are as they were
    assert await snapshot(fresh) == before


@pytest.mark.parametrize(
    "statements", [(MARKER, MARKER_ZERO), (MARKER, MARKER_ZERO, CASES)], ids=["marker", "cases"]
)
async def test_an_earlier_overhaul_schema_is_refused_untouched(
    statements: tuple[str, ...], ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a schema that an earlier overhaul build marked at version 0, with or without a cases
    # table
    async with schema_holding(ontograph_test_database, tmp_path, *statements) as settings:
        before = await relations(settings)
        database = Database(settings)
        try:
            # When it is initialized
            with pytest.raises(ForeignSchema) as refused:
                await database.initialize()
        finally:
            await database.close()

        # Then it is refused with the earlier-build sentence, and left as it was
        assert str(refused.value) == EARLIER_BUILD
        assert await relations(settings) == before
