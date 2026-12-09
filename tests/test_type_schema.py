import json

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_dataset_support import dataset_lab as dataset_lab

from harbor.config import Settings
from harbor.database import Database

pytestmark = pytest.mark.anyio
TABLES = [
    "ontology_interfaces",
    "ontology_type_states",
    "ontology_value_types",
    "ontology_violations",
]
INSERT = text(
    "INSERT INTO {table} (id, version, payload) VALUES ('crate_count', 1, CAST(:payload AS jsonb))"
)
COUNT = text("SELECT count(*) FROM {table}")
CHANGES = ["UPDATE {table} SET payload = '{{}}'", "DELETE FROM {table}", "TRUNCATE {table}"]
VALUE = {"id": "crate_count", "version": 1, "label": "Crates", "base": "integer", "minimum": 0}


async def scalar(database: Database, sql: str, params: dict[str, object] | None = None) -> object:
    async with database.sessions() as session:
        return await session.scalar(text(sql), params or {})


async def execute(database: Database, sql: str, params: dict[str, object] | None = None) -> None:
    async with database.engine.begin() as connection:
        await connection.execute(text(sql), params or {})


async def test_fresh_database_carries_marker_one_and_the_type_tables(settings: Settings) -> None:
    database = Database(settings)
    try:
        assert await scalar(database, "SELECT max(version) FROM ontograph_schema") == 1
        async with database.sessions() as session:
            tables = await session.scalars(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = current_schema() AND table_name = ANY(:names) ORDER BY 1"
                ),
                {"names": TABLES},
            )
            assert list(tables) == TABLES
    finally:
        await database.close()


async def test_new_types_start_active(dataset_lab: None, settings: Settings) -> None:
    database = Database(settings)
    try:
        assert (
            await scalar(
                database,
                "SELECT string_agg(type_id || ':' || status, ',' ORDER BY type_id) "
                "FROM ontology_type_states",
            )
            == "employed:active,organization:active,person:active"
        )
    finally:
        await database.close()


async def refuse_every_change(database: Database, table: str) -> None:
    for statement in CHANGES:
        with pytest.raises(DBAPIError) as error:
            await execute(database, statement.format(table=table))
        assert "Type versions are immutable; create a new version" in str(error.value)
        assert getattr(error.value.orig, "sqlstate", None) == "23000"
    assert await scalar(database, COUNT.text.format(table=table)) == 1


@pytest.mark.parametrize("table", ["ontology_value_types", "ontology_interfaces"])
async def test_value_type_and_interface_versions_refuse_change(
    dataset_lab: None, settings: Settings, table: str
) -> None:
    database = Database(settings)
    payload = (
        VALUE
        if table == "ontology_value_types"
        else {
            "id": "crate_count",
            "version": 1,
            "label": "Party",
            "properties": [{"name": "country", "label": "Country", "kind": "text"}],
        }
    )
    try:
        # Given a stored version
        await execute(
            database,
            INSERT.text.format(table=table),
            {"payload": json.dumps(payload)},
        )
        # When it is updated, deleted or truncated, Then each is refused
        await refuse_every_change(database, table)
        # And with the workspace row gone, which once cascaded as the case row, nothing changes
        await execute(database, "DELETE FROM workspace_meta")
        await refuse_every_change(database, table)
        assert await scalar(database, "SELECT count(*) FROM ontology_type_states") == 3
    finally:
        await database.close()


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO ontology_type_states (type_kind, type_id, status, revision, updated_by) "
        "VALUES ('object', 'x', 'retired', 0, 'u')",
        "INSERT INTO ontology_type_states (type_kind, type_id, status, revision, updated_by) "
        "VALUES ('table', 'x', 'active', 0, 'u')",
        "INSERT INTO ontology_violations (record_kind, record_id, property, rule, detail) "
        "VALUES ('object', 'x', 'p', 'size', '{}')",
        "INSERT INTO ontology_violations (record_kind, record_id, property, rule, detail) "
        "VALUES ('assertion', 'x', 'p', 'range', '{}')",
    ],
)
async def test_check_constraints_refuse_bad_values(
    dataset_lab: None, settings: Settings, statement: str
) -> None:
    database = Database(settings)
    try:
        with pytest.raises(DBAPIError) as error:
            await execute(database, statement)
        assert "check" in str(error.value).lower()
    finally:
        await database.close()
