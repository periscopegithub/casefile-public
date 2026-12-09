import json
from typing import Any

import pytest
from object_set_seed import seed_sets
from sqlalchemy import select, text, tuple_
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import JSONB

from harbor import object_sets
from harbor.config import Settings
from harbor.database import Database
from harbor.object_set_contracts import ObjectQuery
from harbor.ontology_rows import ObjectRow
from harbor.source_policy import ALLOW_ALL

pytestmark = pytest.mark.anyio


def jsonb_literal(self: JSONB, dialect: Any) -> Any:
    return lambda value: "'" + json.dumps(value).replace("'", "''") + "'::jsonb"


async def plan(session: Any, statement: Any) -> str:
    sql = str(
        statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )
    rows = await session.execute(text("EXPLAIN " + sql))
    return "\n".join(row[0] for row in rows)


async def test_type_equality_and_keyset_use_the_query_indexes(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(JSONB, "literal_processor", jsonb_literal, raising=False)
    database = Database(settings)
    try:
        await seed_sets(database)
        async with database.engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO ontology_objects"
                    " (id, type_id, type_version, name, version, payload,"
                    " name_source_id, property_sources)"
                    " SELECT 'X' || n, 'person', 1, 'Bulk ' || n, 1,"
                    " jsonb_build_object('id', 'X' || n, 'type_id', 'person', 'name', 'Bulk ' || n,"
                    " 'properties', jsonb_build_object('age', n % 90, 'country', 'C' || (n % 40)),"
                    " 'name_source_id', 'T0001',"
                    " 'property_sources', jsonb_build_object('age', 'T0001', 'country', 'T0001')),"
                    " 'T0001', jsonb_build_object('age', 'T0001', 'country', 'T0001')"
                    " FROM generate_series(1, 2000) AS n"
                )
            )
            await connection.execute(text("ANALYZE ontology_objects"))
        async with database.sessions.begin() as session:
            await session.execute(text("SET LOCAL enable_seqscan = off"))
            maps = await object_sets.type_maps(session)

            def compiled(raw: dict[str, Any]) -> Any:
                node = ObjectQuery.model_validate({"set": raw}).set
                return object_sets.compile_set(node, maps.object_types, ALLOW_ALL)

            by_type = await plan(session, compiled({"kind": "base", "types": ["vessel"]}))
            assert "ontology_objects_type" in by_type
            equality = await plan(
                session,
                compiled(
                    {
                        "kind": "base",
                        "filters": [{"property": "country", "op": "equals", "value": "C7"}],
                    }
                ),
            )
            assert "ontology_objects_properties" in equality
            keyset = (
                select(ObjectRow.id)
                .where(tuple_(ObjectRow.name, ObjectRow.id) > tuple_("Bulk 500", "X500"))
                .order_by(ObjectRow.name, ObjectRow.id)
                .limit(26)
            )
            assert "ontology_objects_name_id" in await plan(session, keyset)
    finally:
        await database.close()
