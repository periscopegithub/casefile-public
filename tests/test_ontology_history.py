from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_objects import scenario_evidence, scenario_ontology

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology_writes import Cause
from harbor.schemas import Workspace, WorkspaceMeta
from harbor.store import save_workspace_with_ontology

TEST_CAUSE = Cause("test", "setup", "test")

pytestmark = pytest.mark.anyio
DIGEST = "SELECT md5(string_agg(t::text, ',' ORDER BY t::text)) FROM ontology_record_versions t"
GONE = [
    "DELETE FROM workspace_meta",
    "DELETE FROM ontology_assertions",
    "DELETE FROM ontology_links",
    "DELETE FROM ontology_objects",
]


@pytest.fixture
async def database(settings: Settings) -> AsyncIterator[Database]:
    database = Database(settings)
    evidence = scenario_evidence()
    workspace = Workspace(
        meta=WorkspaceMeta(title="Harbor Ledger", description="Synthetic"),
        evidence=evidence,
        ontology=scenario_ontology(evidence),
    )
    try:
        async with database.sessions.begin() as session:
            await save_workspace_with_ontology(session, workspace, TEST_CAUSE)
        yield database
    finally:
        await database.close()


async def scalar(database: Database, statement: str) -> object:
    async with database.sessions() as session:
        return await session.scalar(text(statement))


async def test_writes_record_one_history_row_per_record_and_initialize_keeps_them(
    database: Database,
) -> None:
    # Given a scenario written through the ontology writes
    # When the schema is initialized twice more
    await database.initialize()
    await database.initialize()

    # Then the marker stays at 1 and every record has exactly its one creation row
    assert await scalar(database, "SELECT max(version) FROM ontograph_schema") == 1
    mismatched = await scalar(
        database,
        "SELECT (SELECT count(*) FROM ontology_objects WHERE version <> (payload->>'version')::int)"
        " + (SELECT count(*) FROM ontology_links WHERE version <> (payload->>'version')::int)",
    )
    assert mismatched == 0
    counts = await scalar(
        database,
        "SELECT json_build_object("
        "'object', (SELECT count(*) FROM ontology_objects), "
        "'link', (SELECT count(*) FROM ontology_links), "
        "'assertion', (SELECT count(*) FROM ontology_assertions))",
    )
    history = await scalar(
        database,
        "SELECT json_object_agg(kind, n) FROM (SELECT kind, count(*) AS n "
        "FROM ontology_record_versions WHERE operation = 'created' "
        "AND cause_kind = 'setup' GROUP BY kind) AS counts",
    )
    assert counts == history
    assert isinstance(counts, dict) and all(counts.values())
    assert await scalar(database, "SELECT count(*) FROM ontology_record_versions") == sum(
        counts.values()
    )


async def test_history_matches_current_records(database: Database) -> None:
    mismatched = await scalar(
        database,
        "SELECT count(*) FROM ontology_objects o JOIN ontology_record_versions h "
        "ON h.kind = 'object' AND h.record_id = o.id "
        "WHERE h.version <> o.version OR h.payload <> o.payload",
    )
    assert mismatched == 0


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE ontology_record_versions SET actor = 'someone-else'",
        "UPDATE ontology_record_versions SET payload = payload",
        "DELETE FROM ontology_record_versions WHERE ctid = "
        "(SELECT ctid FROM ontology_record_versions LIMIT 1)",
        "TRUNCATE ontology_record_versions",
    ],
)
async def test_history_is_append_only(database: Database, statement: str) -> None:
    before = await scalar(database, DIGEST)

    with pytest.raises(DBAPIError) as error:
        async with database.engine.begin() as connection:
            await connection.execute(text(statement))
    assert "History rows are immutable" in str(error.value)

    after = await scalar(database, DIGEST)
    assert after == before


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE ontology_record_versions SET actor = 'someone-else'",
        "DELETE FROM ontology_record_versions",
        "TRUNCATE ontology_record_versions",
    ],
)
async def test_history_refuses_update_delete_and_truncate_without_its_workspace(
    database: Database, statement: str
) -> None:
    # Given the workspace row and every live record gone, as deleting a case once left them
    async with database.engine.begin() as connection:
        for gone in GONE:
            await connection.execute(text(gone))
    before = await scalar(database, DIGEST)
    assert before is not None

    # When the history is updated, deleted or truncated
    with pytest.raises(DBAPIError) as error:
        async with database.engine.begin() as connection:
            await connection.execute(text(statement))

    # Then the database refuses, and every history row is still there
    assert "History rows are immutable" in str(error.value)
    assert getattr(error.value.orig, "sqlstate", None) == "23000"
    assert await scalar(database, DIGEST) == before


async def test_new_databases_have_version_columns(database: Database) -> None:
    columns = await scalar(
        database,
        "SELECT string_agg(table_name || '.' || column_name || ':' || is_nullable, ',' "
        "ORDER BY table_name) FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND column_name = 'version' "
        "AND table_name IN ('ontology_objects', 'ontology_links')",
    )
    assert columns == "ontology_links.version:NO,ontology_objects.version:NO"
