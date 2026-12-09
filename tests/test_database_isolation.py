import json
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any, Final
from uuid import uuid4

import anyio
import asyncpg
import conftest
import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from typer.testing import CliRunner

import harbor.config
import harbor.database
from harbor import cli
from harbor.config import Settings
from harbor.database import Database
from harbor.main import create_app
from harbor.maintenance import MaintenanceError, export_backup, import_backup
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio

LOCAL: Final = "postgresql+asyncpg://harbor:harbor@127.0.0.1:55432"
CASEFILE: Final = (
    "This database schema holds Casefile data. Ontograph needs its own database: see README, Setup."
)
UNKNOWN: Final = "This database schema holds tables Ontograph didn't create: see README, Setup."
EARLIER_BUILD: Final = (
    "This schema was created by an earlier overhaul build; drop it and run harbor init again."
)
FOREIGN_ARCHIVE: Final = "This archive is not an Ontograph backup."
MARKER: Final = (
    "CREATE TABLE ontograph_schema "
    "(version integer PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
)
EARLIER_MARKER: Final = (MARKER, "INSERT INTO ontograph_schema (version) VALUES (0)")
WAVE_1_SCHEMA: Final = (
    MARKER,
    "INSERT INTO ontograph_schema (version) VALUES (1)",
    "CREATE TABLE memberships (user_id varchar(100) PRIMARY KEY, role varchar(20) NOT NULL)",
    "INSERT INTO memberships VALUES ('local-developer', 'reviewer')",
)
MARKER_COLUMNS: Final = (
    "SELECT column_name, data_type, is_nullable, column_default FROM information_schema.columns "
    "WHERE table_schema = :schema AND table_name = 'ontograph_schema' ORDER BY ordinal_position"
)
MARKER_KEY: Final = (
    "SELECT k.column_name FROM information_schema.table_constraints c "
    "JOIN information_schema.key_column_usage k USING (constraint_schema, constraint_name) "
    "WHERE c.table_schema = :schema AND c.table_name = 'ontograph_schema' "
    "AND c.constraint_type = 'PRIMARY KEY'"
)
CASEFILE_TABLES: Final = {
    "cases": (
        "CREATE TABLE cases (id text PRIMARY KEY, workspace_json text NOT NULL)",
        "INSERT INTO cases VALUES ('harbor-ledger', '{}')",
    ),
    "schema_versions": (
        "CREATE TABLE schema_versions (version integer PRIMARY KEY)",
        "INSERT INTO schema_versions VALUES (23)",
    ),
}
CASEFILE_SCHEMA: Final = tuple(sql for statements in CASEFILE_TABLES.values() for sql in statements)
UNREADABLE_MARKER: Final = "CREATE TABLE ontograph_schema (id integer PRIMARY KEY)"
SEQUENCE_MARKER: Final = "CREATE SEQUENCE ontograph_schema"
FOREIGN_TABLES: Final = {
    "another-table": ("CREATE TABLE notes (id text PRIMARY KEY)",),
    "a-partitioned-table": (
        "CREATE TABLE readings (taken date NOT NULL) PARTITION BY RANGE (taken)",
    ),
    "a-view": ("CREATE VIEW totals AS SELECT 1 AS total",),
    "a-materialized-view": ("CREATE MATERIALIZED VIEW totals AS SELECT 1 AS total",),
    "a-sequence": ("CREATE SEQUENCE notes_id_seq",),
    "a-sequence-in-place-of-the-marker": (SEQUENCE_MARKER,),
    "a-composite-type-in-place-of-the-marker": (
        "CREATE TYPE ontograph_schema AS (version integer)",
    ),
    "an-empty-marker": (MARKER,),
    "a-marker-this-build-does-not-know": (
        MARKER,
        "INSERT INTO ontograph_schema (version) VALUES (99)",
    ),
    "a-marker-without-a-version-column": (
        UNREADABLE_MARKER,
        "INSERT INTO ontograph_schema VALUES (0)",
    ),
    "a-marker-with-a-text-version": (
        "CREATE TABLE ontograph_schema (version text PRIMARY KEY)",
        "INSERT INTO ontograph_schema VALUES ('0')",
    ),
    "a-marker-without-a-primary-key": (
        "CREATE TABLE ontograph_schema (version integer)",
        "INSERT INTO ontograph_schema VALUES (0)",
    ),
    "a-view-in-place-of-the-marker": ("CREATE VIEW ontograph_schema AS SELECT 0 AS version",),
}
DATABASE_COMMANDS: Final = {
    "init": ("init",),
    "serve": ("serve",),
    "worker": ("worker", "--once"),
    "backup": ("backup", "{data}/backup.json"),
    "restore": ("restore", "{data}/backup.json"),
    "admin": ("admin", "add", "analyst", "--name", "Analyst"),
}


def isolated(url: str, data_dir: Path) -> Settings:
    return Settings(
        database_url=url, database_schema="test_ontograph_" + uuid4().hex, data_dir=data_dir
    )


async def execute(settings: Settings, *statements: str) -> None:
    database = Database(settings)
    try:
        async with database.engine.begin() as connection:
            for statement in statements:
                await connection.execute(text(statement))
    finally:
        await database.close()


async def build(settings: Settings, *statements: str) -> None:
    schema = settings.database_schema
    await execute(
        settings, f'CREATE SCHEMA "{schema}"', f'SET LOCAL search_path TO "{schema}"', *statements
    )


async def drop(settings: Settings) -> None:
    await execute(settings, f'DROP SCHEMA IF EXISTS "{settings.database_schema}" CASCADE')


@asynccontextmanager
async def schema_holding(url: str, data_dir: Path, *statements: str) -> AsyncIterator[Settings]:
    settings = isolated(url, data_dir)
    await build(settings, *statements)
    try:
        yield settings
    finally:
        await drop(settings)


@contextmanager
def sync_schema_holding(url: str, data_dir: Path, *statements: str) -> Iterator[Settings]:
    # For the CLI tests, which are sync because each command runs its own event loop.
    settings = isolated(url, data_dir)
    anyio.run(build, settings, *statements)
    try:
        yield settings
    finally:
        anyio.run(drop, settings)


async def tables(settings: Settings) -> list[str]:
    # Every relation that can exist on its own: indexes always belong to a table.
    database = Database(settings)
    try:
        async with database.engine.connect() as connection:
            return list(
                await connection.scalars(
                    text(
                        "SELECT c.relname FROM pg_catalog.pg_class c "
                        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = :schema "
                        "AND c.relkind IN ('r', 'p', 'f', 'v', 'm', 'S', 'c') ORDER BY 1"
                    ),
                    {"schema": settings.database_schema},
                )
            )
    finally:
        await database.close()


@contextmanager
def recorded(database: Database) -> Iterator[list[str]]:
    statements: list[str] = []

    def record(*args: Any) -> None:
        statements.append(args[2])

    event.listen(database.engine.sync_engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(database.engine.sync_engine, "before_cursor_execute", record)


def only_reads(statements: list[str]) -> bool:
    return bool(statements) and all(
        statement.lstrip().upper().startswith(("SELECT", "SHOW")) for statement in statements
    )


async def marker_versions(url: str) -> list[int]:
    database = Database(Settings(database_url=url, database_schema="public"))
    try:
        async with database.engine.connect() as connection:
            return list(await connection.scalars(text("SELECT version FROM ontograph_schema")))
    finally:
        await database.close()


async def drop_database(url: str) -> None:
    name = make_url(url).database
    assert name is not None and re.fullmatch(r"ontograph_tst[0-9a-f]{32}", name)
    engine = create_async_engine(make_url(url).set(database="postgres"))
    try:
        async with engine.connect() as connection:
            connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        await engine.dispose()


def cli_environment(settings: Settings) -> dict[str, str]:
    return {
        "HARBOR_DATABASE_URL": settings.database_url,
        "HARBOR_DATABASE_SCHEMA": settings.database_schema,
        "HARBOR_DATA_DIR": str(settings.data_dir),
    }


def listings(output: str) -> tuple[list[str], list[str]]:
    lines = dict(
        line.split(": ", 1) for line in output.splitlines() if line.startswith("Databases")
    )
    return lines["Databases before"].split(", "), lines["Databases after"].split(", ")


@pytest.fixture
async def empty(ontograph_test_database: str, tmp_path: Path) -> AsyncIterator[Settings]:
    async with schema_holding(ontograph_test_database, tmp_path) as settings:
        yield settings


@pytest.fixture
async def casefile(ontograph_test_database: str, tmp_path: Path) -> AsyncIterator[Settings]:
    async with schema_holding(ontograph_test_database, tmp_path, *CASEFILE_SCHEMA) as settings:
        yield settings


@pytest.fixture
def casefile_schema(ontograph_test_database: str, tmp_path: Path) -> Iterator[Settings]:
    with sync_schema_holding(ontograph_test_database, tmp_path, *CASEFILE_SCHEMA) as settings:
        yield settings


@pytest.fixture
async def foreign_table(ontograph_test_database: str, tmp_path: Path) -> AsyncIterator[Settings]:
    # A foreign table needs a wrapper and a server, and both belong to the whole database.
    suffix = uuid4().hex
    wrapper, server = f"test_wrapper_{suffix}", f"test_server_{suffix}"
    statements = (
        f"CREATE FOREIGN DATA WRAPPER {wrapper}",
        f"CREATE SERVER {server} FOREIGN DATA WRAPPER {wrapper}",
        f"CREATE FOREIGN TABLE notes (id text) SERVER {server}",
    )
    try:
        async with schema_holding(ontograph_test_database, tmp_path, *statements) as settings:
            yield settings
    finally:
        await execute(
            Settings(database_url=ontograph_test_database, database_schema="public"),
            f"DROP SERVER IF EXISTS {server} CASCADE",
            f"DROP FOREIGN DATA WRAPPER IF EXISTS {wrapper} CASCADE",
        )


def test_settings_default_to_the_ontograph_database_and_maintain_it_through_postgres(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given no database URL in the environment or a dotenv file, another server's URL, and a URL
    # whose query names a database of its own
    monkeypatch.delenv("HARBOR_DATABASE_URL", raising=False)
    remote = "postgresql+asyncpg://analyst:pw@db.internal:6543/ontograph_qa"
    redirected = LOCAL + "/ontograph?database=harbor&ssl=disable"

    # When the settings are read
    default = Settings(_env_file=None)
    other = Settings(_env_file=None, database_url=remote)
    sneaky = Settings(_env_file=None, database_url=redirected)

    # Then Ontograph's own database is the default, maintained through postgres on the same
    # server, whatever database the query names
    assert default.database_url == LOCAL + "/ontograph"
    assert default.maintenance_database_url == LOCAL + "/postgres"
    assert other.maintenance_database_url == (
        "postgresql+asyncpg://analyst:pw@db.internal:6543/postgres"
    )
    assert sneaky.maintenance_database_url == LOCAL + "/postgres?ssl=disable"
    assert harbor.config.connected_database(sneaky.maintenance_database_url) == "postgres"


def test_a_database_named_in_the_url_query_wins_over_the_one_in_its_path() -> None:
    # Given URLs naming a database in their path, in their query too, or nowhere
    opens = harbor.config.connected_database

    # When the database each one opens is read, then it is the driver's reading: the query wins
    assert opens(LOCAL + "/ontograph") == "ontograph"
    assert opens(LOCAL + "/ontograph?ssl=disable") == "ontograph"
    assert opens(LOCAL + "/ontograph?database=harbor") == "harbor"
    assert opens(LOCAL) == ""


@pytest.mark.parametrize(
    "configured",
    [
        LOCAL + "/harbor",
        LOCAL + "/harbor?database=harbor",
        LOCAL + "/ontograph_test?database=casefile_preproduction",
        LOCAL + "/postgres?dbname=harbor&database=harbor&ssl=disable",
    ],
    ids=["path", "path-and-query", "query", "both-query-keys"],
)
def test_the_test_database_is_ontograph_test_whatever_the_environment_names(
    configured: str,
) -> None:
    # Given an environment URL that names another database in its path or its query
    # When the test fixtures derive their database from it
    url = conftest.ontograph_test_url(configured)

    # Then they keep only its server, credentials and other options, and open ontograph_test
    assert harbor.config.connected_database(url) == "ontograph_test"
    assert (url.host, url.port, url.username, url.password) == (
        "127.0.0.1",
        55432,
        "harbor",
        "harbor",
    )
    assert not {"database", "dbname"} & set(url.query)


async def test_each_test_gets_a_fresh_marked_schema_in_ontograph_test(settings: Settings) -> None:
    # Given the shared per-test settings
    database = Database(settings)
    try:
        # When its database is asked where it is and what marks it
        async with database.engine.connect() as connection:
            where = (
                await connection.execute(text("SELECT current_database(), current_schema()"))
            ).one()
            versions = list(await connection.scalars(text("SELECT version FROM ontograph_schema")))
    finally:
        await database.close()

    # Then it is a test_ontograph_ schema of its own in ontograph_test, initialized at version 1
    assert re.fullmatch(r"test_ontograph_[0-9a-f]{32}", settings.database_schema)
    assert harbor.config.connected_database(settings.database_url) == "ontograph_test"
    assert tuple(where) == ("ontograph_test", settings.database_schema)
    assert versions == [1]
    assert Settings().database_url == settings.database_url


async def test_initializing_an_empty_schema_marks_it_at_version_one_once(empty: Settings) -> None:
    # Given an empty schema in ontograph_test
    database = Database(empty)
    try:
        # When it is initialized twice
        await database.initialize()
        await database.initialize()

        # Then the marker holds version 1 once, in its planned shape, and the schema is accepted
        async with database.engine.connect() as connection:
            versions = list(await connection.scalars(text("SELECT version FROM ontograph_schema")))
            schema = {"schema": empty.database_schema}
            columns = (await connection.execute(text(MARKER_COLUMNS), schema)).all()
            key = list(await connection.scalars(text(MARKER_KEY), schema))
        await database.verify_schema()
    finally:
        await database.close()
    assert versions == [1]
    assert [tuple(column) for column in columns] == [
        ("version", "integer", "NO", None),
        ("applied_at", "timestamp with time zone", "NO", "now()"),
    ]
    assert key == ["version"]


async def test_verifying_a_schema_only_reads(empty: Settings) -> None:
    # Given an empty schema, and a record of every statement sent to it
    database = Database(empty)
    try:
        with recorded(database) as statements:
            # When it is verified
            await database.verify_schema()
    finally:
        await database.close()

    # Then it is accepted after reads alone, and still holds nothing, not even the marker
    assert only_reads(statements), statements
    assert await tables(empty) == []


async def test_a_missing_schema_counts_as_empty(
    ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a schema name that nothing has created
    settings = isolated(ontograph_test_database, tmp_path)
    database = Database(settings)
    try:
        # When the guard looks at it, then it lets it through
        async with database.engine.connect() as connection:
            await harbor.database.refuse_foreign_schema(connection, settings.database_schema)
    finally:
        await database.close()
    assert await tables(settings) == []


@pytest.mark.parametrize(
    "names",
    [("cases", "schema_versions"), ("cases",), ("schema_versions",)],
    ids=["both", "cases", "schema_versions"],
)
async def test_a_schema_holding_casefile_tables_is_refused_untouched(
    names: tuple[str, ...], ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a schema holding Casefile's tables and rows, without Ontograph's marker
    statements = [sql for name in names for sql in CASEFILE_TABLES[name]]
    async with schema_holding(ontograph_test_database, tmp_path, *statements) as settings:
        database = Database(settings)
        try:
            # When it is verified, and when it is initialized
            with pytest.raises(harbor.database.ForeignSchema) as verified:
                await database.verify_schema()
            with pytest.raises(harbor.database.ForeignSchema) as initialized:
                await database.initialize()
        finally:
            await database.close()

        # Then both refuse with the Casefile sentence, and the schema holds exactly what it held
        assert str(verified.value) == str(initialized.value) == CASEFILE
        assert await tables(settings) == sorted(names)


@pytest.mark.parametrize(
    "statements",
    [EARLIER_MARKER, (*EARLIER_MARKER, *CASEFILE_SCHEMA), WAVE_1_SCHEMA],
    ids=["marker-0", "marker-0-and-casefile-tables", "marker-1-and-memberships"],
)
async def test_a_schema_from_an_earlier_overhaul_build_is_refused_untouched(
    statements: tuple[str, ...], ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a schema that an earlier overhaul build marked at version 0, alone or beside the
    # Casefile tables that build still made, or that a Wave 1 build marked at version 1 while it
    # kept global roles in memberships
    async with schema_holding(ontograph_test_database, tmp_path, *statements) as settings:
        before = await tables(settings)
        database = Database(settings)
        try:
            # When it is verified, and when it is initialized
            with pytest.raises(harbor.database.ForeignSchema) as verified:
                await database.verify_schema()
            with pytest.raises(harbor.database.ForeignSchema) as initialized:
                await database.initialize()
        finally:
            await database.close()

        # Then both refuse with the earlier-build sentence, and the schema is left as it was
        assert str(verified.value) == str(initialized.value) == EARLIER_BUILD
        assert await tables(settings) == before


async def test_initialize_refuses_a_casefile_schema_before_writing_anything(
    casefile: Settings,
) -> None:
    # Given a schema holding Casefile data, and a record of every statement sent to it
    database = Database(casefile)
    try:
        with recorded(database) as statements:
            # When it is initialized
            with pytest.raises(harbor.database.ForeignSchema):
                await database.initialize()
    finally:
        await database.close()

    # Then it took its lock and read the catalog, and sent no DDL or write before refusing
    assert only_reads(statements), statements


@pytest.mark.parametrize("statements", FOREIGN_TABLES.values(), ids=FOREIGN_TABLES.keys())
async def test_a_schema_holding_tables_ontograph_did_not_create_is_refused_untouched(
    statements: tuple[str, ...], ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given an unmarked schema holding a relation of any kind, or a marker this build cannot vouch
    # for
    async with schema_holding(ontograph_test_database, tmp_path, *statements) as settings:
        before = await tables(settings)
        database = Database(settings)
        try:
            # When it is verified, and when it is initialized
            with pytest.raises(harbor.database.ForeignSchema) as verified:
                await database.verify_schema()
            with pytest.raises(harbor.database.ForeignSchema) as initialized:
                await database.initialize()
        finally:
            await database.close()

        # Then both refuse it as foreign, and it is left as it was
        assert str(verified.value) == str(initialized.value) == UNKNOWN
        assert await tables(settings) == before


async def test_a_schema_holding_only_a_foreign_table_is_refused_untouched(
    foreign_table: Settings,
) -> None:
    # Given a schema whose only relation is a foreign table
    database = Database(foreign_table)
    try:
        # When it is initialized
        with pytest.raises(harbor.database.ForeignSchema) as refused:
            await database.initialize()
    finally:
        await database.close()

    # Then it is refused as foreign, and still holds just that table
    assert str(refused.value) == UNKNOWN
    assert await tables(foreign_table) == ["notes"]


async def test_the_api_refuses_to_start_on_a_casefile_schema(casefile: Settings) -> None:
    # Given an app configured for a schema holding Casefile data
    app = create_app(casefile)

    # When its lifespan starts
    with pytest.raises(harbor.database.ForeignSchema) as refused:
        async with app.router.lifespan_context(app):
            pass

    # Then it refuses before serving anything, and the schema is unchanged
    assert str(refused.value) == CASEFILE
    assert await tables(casefile) == ["cases", "schema_versions"]


async def test_the_worker_refuses_to_start_on_a_casefile_schema(casefile: Settings) -> None:
    # Given a schema holding Casefile data
    # When the worker starts on it
    with pytest.raises(harbor.database.ForeignSchema) as refused:
        await run_worker(casefile, once=True)

    # Then it refuses before initializing anything
    assert str(refused.value) == CASEFILE
    assert await tables(casefile) == ["cases", "schema_versions"]


@pytest.mark.parametrize(
    "head",
    [
        {},
        {"format": "ontograph-backup", "version": True},
        {"format": "ontograph-backup", "version": 1.0},
    ],
    ids=["casefile", "version-true", "version-one-point-zero"],
)
async def test_restore_refuses_an_archive_that_is_not_an_ontograph_backup_untouched(
    head: dict[str, object], settings: Settings, empty: Settings, tmp_path: Path
) -> None:
    # Given a backup, and a copy with the same payload and checksum under another envelope:
    # Casefile's, which has no format or version, or a version equal to 1 that is not the integer 1
    original = tmp_path / "backup.json"
    await export_backup(settings, original)
    raw = json.loads(original.read_text())
    copy = tmp_path / "copy.json"
    copy.write_text(json.dumps({**head, "payload": raw["payload"], "sha256": raw["sha256"]}))

    # When the copy is restored into an empty schema
    with pytest.raises(MaintenanceError) as refused:
        await import_backup(empty, copy)

    # Then it is refused as not an Ontograph backup, and the schema still holds nothing
    assert str(refused.value) == FOREIGN_ARCHIVE
    assert await tables(empty) == []

    # When the original is restored there instead, then it is accepted
    await import_backup(empty, original)
    assert "workspace_meta" in await tables(empty)


@pytest.mark.parametrize("command", DATABASE_COMMANDS.values(), ids=DATABASE_COMMANDS.keys())
def test_every_command_that_opens_the_database_stops_at_a_casefile_schema(
    command: tuple[str, ...], casefile_schema: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given a schema holding Casefile data, and a server and worker that must never be reached
    def unreachable(*_: object, **__: object) -> None:
        raise AssertionError("reached past the schema guard")

    monkeypatch.setattr(cli.uvicorn, "run", unreachable)
    monkeypatch.setattr(cli, "run_worker", unreachable)
    data = casefile_schema.data_dir

    # When the command runs against it
    result = CliRunner().invoke(
        cli.app, [part.format(data=data) for part in command], env=cli_environment(casefile_schema)
    )

    # Then it exits 2 with the Casefile sentence on stderr, having changed nothing
    assert result.exit_code == 2, result.output
    assert CASEFILE in result.stderr.splitlines()
    assert anyio.run(tables, casefile_schema) == ["cases", "schema_versions"]
    assert not (data / "backup.json").exists()


@pytest.mark.parametrize(
    "command,marker",
    [
        ("init", UNREADABLE_MARKER),
        ("backup", UNREADABLE_MARKER),
        ("admin", UNREADABLE_MARKER),
        ("init", SEQUENCE_MARKER),
    ],
    ids=["init", "backup", "admin", "init-sequence"],
)
def test_commands_stop_with_exit_2_at_a_marker_they_cannot_read_too(
    command: str, marker: str, ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a schema whose ontograph_schema has no version column, or is not a table at all
    with sync_schema_holding(ontograph_test_database, tmp_path, marker) as settings:
        # When the command runs against it
        arguments = [part.format(data=tmp_path) for part in DATABASE_COMMANDS[command]]
        result = CliRunner().invoke(cli.app, arguments, env=cli_environment(settings))

        # Then it exits 2 with the didn't-create sentence on stderr, having changed nothing
        assert result.exit_code == 2, result.output
        assert UNKNOWN in result.stderr.splitlines()
        assert anyio.run(tables, settings) == ["ontograph_schema"]
        assert not (tmp_path / "backup.json").exists()


def test_init_stops_at_a_wave_1_schema_that_still_holds_memberships(
    ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a schema that a Wave 1 build marked at version 1, with its global roles in memberships
    with sync_schema_holding(ontograph_test_database, tmp_path, *WAVE_1_SCHEMA) as settings:
        # When harbor init runs against it
        result = CliRunner().invoke(cli.app, ["init"], env=cli_environment(settings))

        # Then it exits 2 with the earlier-build sentence on stderr, having changed nothing
        assert result.exit_code == 2, result.output
        assert EARLIER_BUILD in result.stderr.splitlines()
        assert anyio.run(tables, settings) == ["memberships", "ontograph_schema"]


def test_init_creates_a_missing_ontograph_database_and_then_leaves_it_alone(
    ontograph_test_database: str, tmp_path: Path
) -> None:
    # Given a missing database whose name follows the Ontograph rule
    name = "ontograph_tst" + uuid4().hex
    url = make_url(ontograph_test_database).set(database=name).render_as_string(hide_password=False)
    environment = {
        "HARBOR_DATABASE_URL": url,
        "HARBOR_DATABASE_SCHEMA": "public",
        "HARBOR_DATA_DIR": str(tmp_path),
    }
    try:
        # When init runs with --create-database, and then runs again
        first = CliRunner().invoke(cli.app, ["init", "--create-database"], env=environment)
        second = CliRunner().invoke(cli.app, ["init", "--create-database"], env=environment)

        # Then the first run creates it between its two listings, the second finds it in place,
        # and both initialize it
        assert first.exit_code == 0, first.output
        before, after = listings(first.stdout)
        assert name not in before and name in after
        assert second.exit_code == 0, second.output
        assert all(name in listing for listing in listings(second.stdout))
        assert anyio.run(marker_versions, url) == [1]
    finally:
        anyio.run(drop_database, url)


@pytest.mark.parametrize(
    "path,query,refused",
    [
        ("harbor", {}, "harbor"),
        ("casefile_preproduction", {}, "casefile_preproduction"),
        ("Ontograph", {}, "Ontograph"),
        ("ontograph-qa", {}, "ontograph-qa"),
        ("ontograph_", {}, "ontograph_"),
        ("ontograph", {"database": "harbor"}, "harbor"),
    ],
    ids=["harbor", "casefile_preproduction", "Ontograph", "ontograph-qa", "ontograph_", "query"],
)
def test_init_refuses_to_create_a_database_without_an_ontograph_name_before_connecting(
    path: str,
    query: dict[str, str],
    refused: str,
    ontograph_test_database: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Given a URL naming another database, in its path or its query, and a server that must not
    # be contacted
    async def no_connection(*_: object, **__: object) -> None:
        raise AssertionError("init connected to the database server")

    monkeypatch.setattr(asyncpg, "connect", no_connection)
    url = make_url(ontograph_test_database).set(database=path, query=query)

    # When init is asked to create it
    result = CliRunner().invoke(
        cli.app,
        ["init", "--create-database"],
        env={"HARBOR_DATABASE_URL": url.render_as_string(hide_password=False)},
    )

    # Then it refuses by the name the driver would open, without connecting anywhere
    assert result.exit_code == 2, result.output
    assert f"Refusing to create database {refused}" in result.stderr.splitlines()


@pytest.mark.parametrize(
    "name,creatable",
    [
        ("ontograph", True),
        ("ontograph_test", True),
        ("ontograph_qa_" + "0123456789abcdef" * 2, True),
        ("ontograph_tst" + "0123456789abcdef" * 2, True),
        ("ontograph_" + "a" * 40, True),
        ("ontograph_" + "a" * 41, False),
        ("ontograph__test", False),
        ("ontograph_Test", False),
        ("harbor_ontograph", False),
    ],
)
def test_only_ontograph_database_names_can_be_created(name: str, creatable: bool) -> None:
    # Given a database name; when the creation rule reads it, then only Ontograph's names pass
    assert bool(cli.CREATABLE_DATABASE.fullmatch(name)) is creatable
