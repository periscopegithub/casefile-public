import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from harbor.config import Settings
from harbor.database import Database

pytestmark = pytest.mark.anyio
COLUMNS = (
    "SELECT column_name || ':' || data_type || ':' || character_maximum_length || ':' || "
    "is_nullable FROM information_schema.columns WHERE table_schema = current_schema() "
    "AND table_name = 'chat_turns' AND column_name LIKE 'source%' ORDER BY 1"
)
SOURCE_COLUMNS = [
    "source_relation:character varying:12:YES",
    "source_turn_id:character varying:36:YES",
]
CHECKS = (
    "SELECT conname FROM pg_constraint WHERE conrelid = 'chat_turns'::regclass "
    "AND contype = 'c' AND conname LIKE 'chat_turns_source%' ORDER BY 1"
)
SOURCE_CHECKS = ["chat_turns_source_pair", "chat_turns_source_relation"]
CONVERSATION = (
    "INSERT INTO conversations (id, user_id, title, created_at, updated_at) "
    "VALUES ('sources', 'local-developer', 'Sources', now(), now())"
)
TURN = (
    "INSERT INTO chat_turns (id, conversation_id, sequence, request_id, selected_ids, "
    "source_turn_id, source_relation) VALUES (:id, 'sources', :sequence, :id, "
    "'[]'::jsonb, :source, :relation)"
)


async def rows(database: Database, sql: str) -> list[str]:
    async with database.sessions() as session:
        return [str(row) for row in await session.scalars(text(sql))]


async def execute(database: Database, sql: str, params: dict[str, object] | None = None) -> None:
    async with database.engine.begin() as connection:
        await connection.execute(text(sql), params or {})


async def test_fresh_database_reaches_ontograph_schema_1(settings: Settings) -> None:
    database = Database(settings)
    try:
        assert await rows(database, "SELECT max(version) FROM ontograph_schema") == ["1"]
        assert await rows(database, COLUMNS) == SOURCE_COLUMNS
        assert await rows(database, CHECKS) == SOURCE_CHECKS
    finally:
        await database.close()


@pytest.mark.parametrize(
    ("source", "relation", "check"),
    [
        ("first", None, "chat_turns_source_pair"),
        (None, "edit", "chat_turns_source_pair"),
        ("first", "branch", "chat_turns_source_relation"),
    ],
)
async def test_a_turn_names_both_parts_of_a_known_source_or_neither(
    settings: Settings, source: str | None, relation: str | None, check: str
) -> None:
    database = Database(settings)
    try:
        # Given a conversation with one turn that names no source.
        await execute(database, CONVERSATION)
        params = {"id": "first", "sequence": 1, "source": None, "relation": None}
        await execute(database, TURN, params)
        # When a second turn names half a source, or an unknown relation, and a third a whole one.
        params = {"id": "half", "sequence": 2, "source": source, "relation": relation}
        with pytest.raises(IntegrityError, match=check):
            await execute(database, TURN, params)
        params = {"id": "whole", "sequence": 2, "source": "first", "relation": "regenerate"}
        await execute(database, TURN, params)
        # Then only the turns naming no source or a whole one are stored.
        assert await rows(database, "SELECT id FROM chat_turns ORDER BY sequence") == [
            "first",
            "whole",
        ]
    finally:
        await database.close()


async def test_the_baseline_adds_turn_sources_once(settings: Settings) -> None:
    database = Database(settings)
    try:
        # Given a schema that harbor init already built, holding one turn that names no source.
        await execute(database, CONVERSATION)
        await execute(
            database,
            "INSERT INTO chat_turns (id, conversation_id, sequence, request_id, selected_ids) "
            "VALUES ('older', 'sources', 1, 'older', '[]'::jsonb)",
        )
        # When the baseline runs twice more.
        await database.initialize()
        await database.initialize()
        # Then both columns and both checks exist once, the older turn still names no source, and
        # the marker stays 1.
        assert await rows(database, COLUMNS) == SOURCE_COLUMNS
        assert await rows(database, CHECKS) == SOURCE_CHECKS
        assert await rows(
            database, "SELECT concat_ws(':', id, source_turn_id, source_relation) FROM chat_turns"
        ) == ["older"]
        assert await rows(database, "SELECT version FROM ontograph_schema") == ["1"]
    finally:
        await database.close()
