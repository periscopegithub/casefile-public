import json
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from test_objects import scenario_evidence, scenario_ontology

from harbor.config import Settings
from harbor.database import Database
from harbor.ontology import OntologyError
from harbor.ontology_rows import LinkTypeRow, ObjectTypeRow
from harbor.ontology_writes import Cause
from harbor.schemas import Workspace, WorkspaceMeta
from harbor.store import load_workspace, save_workspace_with_ontology

TEST_CAUSE = Cause("test", "setup", "test")

pytestmark = pytest.mark.anyio
GUARDED = ["ontology_object_types", "ontology_link_types"]
VERSIONED = [*GUARDED, "ontology_value_types", "ontology_interfaces"]
SNAPSHOT = text(
    "SELECT string_agg(id || ':' || version || ':' || md5(payload::text), ',' "
    "ORDER BY id, version) FROM {table}"
)
EXTRA = {
    "ontology_value_types": {
        "id": "crate_count",
        "version": 1,
        "label": "Crates",
        "base": "integer",
        "minimum": 0,
    },
    "ontology_interfaces": {
        "id": "party",
        "version": 1,
        "label": "Party",
        "properties": [{"name": "country", "label": "Country", "kind": "text"}],
    },
}
INSERT = "INSERT INTO {table} (id, version, payload) VALUES (:id, 1, CAST(:payload AS jsonb))"
CHANGES = [
    "UPDATE {table} SET payload = payload",
    "DELETE FROM {table}",
    "TRUNCATE {table} CASCADE",
]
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


async def snapshot(database: Database, tables: list[str] = GUARDED) -> dict[str, str | None]:
    async with database.sessions() as session:
        return {
            table: await session.scalar(text(SNAPSHOT.text.format(table=table))) for table in tables
        }


def refused(error: pytest.ExceptionInfo[DBAPIError]) -> None:
    assert "Type versions are immutable" in str(error.value)


async def test_save_ontology_cannot_overwrite_a_type_version(database: Database) -> None:
    before = await snapshot(database)
    async with database.sessions() as session:
        workspace = await load_workspace(session)
    assert workspace.ontology is not None
    ontology = workspace.ontology
    changed = workspace.model_copy(
        update={
            "ontology": ontology.model_copy(
                update={
                    "object_types": [
                        ontology.object_types[0].model_copy(update={"label": "Overwritten"}),
                        *ontology.object_types[1:],
                    ]
                }
            )
        }
    )

    with pytest.raises(OntologyError, match="immutable"):
        async with database.sessions.begin() as session:
            await save_workspace_with_ontology(session, changed, TEST_CAUSE)

    assert await snapshot(database) == before


@pytest.mark.parametrize("model", [ObjectTypeRow, LinkTypeRow])
async def test_orm_writes_in_a_save_session_are_refused_by_the_database(
    database: Database, model: type[ObjectTypeRow] | type[LinkTypeRow]
) -> None:
    before = await snapshot(database)
    for write in ["payload", "merge", "delete"]:
        with pytest.raises(DBAPIError) as error:
            async with database.sessions.begin() as session:
                row = await session.scalar(select(model).limit(1))
                assert row is not None
                if write == "payload":
                    row.payload = {**row.payload, "label": "Overwritten"}
                elif write == "merge":
                    await session.merge(model(id=row.id, version=row.version, payload={}))
                else:
                    await session.delete(row)
        refused(error)
    assert await snapshot(database) == before


async def test_save_ontology_still_adds_a_new_type_version(database: Database) -> None:
    async with database.sessions() as session:
        workspace = await load_workspace(session)
    assert workspace.ontology is not None
    ontology = workspace.ontology
    newer = ontology.object_types[0].model_copy(update={"version": 2, "label": "Second version"})
    async with database.sessions.begin() as session:
        await save_workspace_with_ontology(
            session,
            workspace.model_copy(
                update={
                    "ontology": ontology.model_copy(
                        update={"object_types": [*ontology.object_types, newer]}
                    )
                }
            ),
            TEST_CAUSE,
        )

    async with database.sessions() as session:
        versions = await session.scalars(
            select(ObjectTypeRow.version).where(ObjectTypeRow.id == newer.id)
        )
        assert sorted(versions) == [1, 2]


@pytest.mark.parametrize("table", GUARDED)
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE {table} SET payload = '{{}}'::jsonb",
        "UPDATE {table} SET payload = payload",
        "UPDATE {table} SET version = version + 100",
        "DELETE FROM {table} WHERE ctid = (SELECT ctid FROM {table} LIMIT 1)",
        "TRUNCATE {table} CASCADE",
    ],
)
async def test_raw_sql_cannot_change_or_remove_a_type_version(
    database: Database, table: str, statement: str
) -> None:
    before = await snapshot(database)
    assert before[table]

    with pytest.raises(DBAPIError) as error:
        async with database.engine.begin() as connection:
            await connection.execute(text(statement.format(table=table)))
    refused(error)

    assert await snapshot(database) == before


async def test_raw_sql_delete_is_refused_after_removing_dependent_objects(
    database: Database,
) -> None:
    before = await snapshot(database)

    with pytest.raises(DBAPIError) as error:
        async with database.engine.begin() as connection:
            await connection.execute(text("DELETE FROM ontology_assertions"))
            await connection.execute(text("DELETE FROM ontology_links"))
            await connection.execute(text("DELETE FROM ontology_objects"))
            await connection.execute(text("DELETE FROM ontology_object_types"))
    refused(error)

    assert await snapshot(database) == before


async def test_type_versions_refuse_update_delete_and_truncate_without_a_workspace(
    database: Database,
) -> None:
    # Given a version in every versioned table, and the workspace row and every live record gone,
    # as deleting a case once left them
    async with database.engine.begin() as connection:
        for table, payload in EXTRA.items():
            await connection.execute(
                text(INSERT.format(table=table)),
                {"id": payload["id"], "payload": json.dumps(payload)},
            )
        for gone in GONE:
            await connection.execute(text(gone))
    before = await snapshot(database, VERSIONED)
    assert all(before.values())

    # When each versioned table is updated, deleted or truncated, Then each is refused
    for table in VERSIONED:
        for statement in CHANGES:
            with pytest.raises(DBAPIError) as error:
                async with database.engine.begin() as connection:
                    await connection.execute(text(statement.format(table=table)))
            refused(error)
            assert getattr(error.value.orig, "sqlstate", None) == "23000"

    # And every version is still there
    assert await snapshot(database, VERSIONED) == before


async def test_initialize_reinstalls_a_dropped_guard_once(database: Database) -> None:
    # Given a schema whose type-version guard was dropped
    async with database.engine.begin() as connection:
        for table in VERSIONED:
            for trigger in ["type_versions_immutable", "type_versions_not_truncated"]:
                await connection.execute(text(f"DROP TRIGGER {trigger} ON {table}"))
        await connection.execute(text("DROP FUNCTION refuse_type_version_change()"))

    # When the schema is initialized twice
    await database.initialize()
    await database.initialize()

    # Then the marker stays at 1, each versioned table has the guard once, and it refuses
    async with database.sessions() as session:
        assert await session.scalar(text("SELECT max(version) FROM ontograph_schema")) == 1
        triggers = await session.execute(
            text(
                "SELECT c.relname, t.tgname FROM pg_trigger t "
                "JOIN pg_class c ON c.oid = t.tgrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE NOT t.tgisinternal AND t.tgname LIKE 'type_versions_%' "
                "AND n.nspname = current_schema() ORDER BY 1, 2"
            )
        )
        assert [tuple(row) for row in triggers] == [
            (table, trigger)
            for table in sorted(VERSIONED)
            for trigger in ["type_versions_immutable", "type_versions_not_truncated"]
        ]
    with pytest.raises(DBAPIError) as error:
        async with database.engine.begin() as connection:
            await connection.execute(text("UPDATE ontology_link_types SET payload = payload"))
    refused(error)
