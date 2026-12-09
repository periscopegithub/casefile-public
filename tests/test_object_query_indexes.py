import pytest
from sqlalchemy import text

from harbor.config import Settings
from harbor.database import Database

pytestmark = pytest.mark.anyio
INDEXES = {
    "ontology_links_type": "USING btree (type_id)",
    "ontology_objects_name_id": "USING btree (name, id)",
    "ontology_objects_properties": "USING gin",
    "ontology_objects_type": "USING btree (type_id)",
}


async def indexes(database: Database) -> dict[str, str]:
    async with database.sessions() as session:
        rows = await session.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = current_schema() "
                "AND tablename IN ('ontology_objects', 'ontology_links') ORDER BY 1"
            )
        )
        return dict(rows.tuples().all())


async def test_the_baseline_adds_the_query_indexes_once(settings: Settings) -> None:
    database = Database(settings)
    try:
        # Given a schema that harbor init created
        before = await indexes(database)

        # When it is initialized twice more
        await database.initialize()
        await database.initialize()

        # Then the same indexes remain, the query indexes among them, at marker version 1
        after = await indexes(database)
        assert after == before
        assert sorted(set(INDEXES) & set(after)) == sorted(INDEXES)
        for name, definition in INDEXES.items():
            assert definition in after[name], name
        assert "jsonb_path_ops" in after["ontology_objects_properties"]
        async with database.sessions() as session:
            assert await session.scalar(text("SELECT max(version) FROM ontograph_schema")) == 1
    finally:
        await database.close()
