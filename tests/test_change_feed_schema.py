import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError
from test_dataset_support import dataset_lab as dataset_lab

from harbor.change_feed import changes_off, next_change
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.ontology_writes import Cause, record_history

pytestmark = pytest.mark.anyio


async def scalar(database: Database, sql: str) -> object:
    async with database.sessions() as session:
        return await session.scalar(text(sql))


SCOPE_COLUMN = (
    "SELECT count(*) FROM information_schema.columns WHERE table_schema = current_schema() "
    "AND table_name = 'jobs' AND column_name = 'scope'"
)
JOB_TRIGGERS = (
    "SELECT tgname, pg_get_triggerdef(oid) FROM pg_trigger WHERE tgrelid = 'jobs'::regclass "
    "AND tgname IN ('jobs_change_set_created', 'jobs_change_set_status') ORDER BY tgname"
)
PUBLISHING_PRIVATE_JOBS = "NEW.kind <> 'admin_test'"


async def test_fresh_database_reaches_ontograph_schema_1(settings: Settings) -> None:
    database = Database(settings)
    try:
        assert await scalar(database, "SELECT max(version) FROM ontograph_schema") == 1
        assert await scalar(database, SCOPE_COLUMN) == 0
        async with database.sessions() as session:
            column = await session.scalar(
                text(
                    "SELECT is_nullable FROM information_schema.columns "
                    "WHERE table_schema = current_schema() "
                    "AND table_name = 'ontology_record_versions' AND column_name = 'change_seq'"
                )
            )
            assert column == "YES"
            index = await session.scalar(
                text(
                    "SELECT count(*) FROM pg_indexes WHERE schemaname = current_schema() "
                    "AND indexname = 'ontology_record_versions_change'"
                )
            )
            assert index == 1
    finally:
        await database.close()


async def test_initialize_restores_the_one_head_and_keeps_its_epoch(
    dataset_lab: None, settings: Settings
) -> None:
    database = Database(settings)
    try:
        # Given a schema whose change sets, head and history trigger are gone
        async with database.engine.begin() as connection:
            await connection.execute(text("DELETE FROM change_sets"))
            await connection.execute(text("DELETE FROM change_heads"))
            await connection.execute(
                text("DROP TRIGGER record_versions_change_set ON ontology_record_versions")
            )
        # When it is initialized, twice
        await database.initialize()
        epoch = await scalar(database, "SELECT epoch FROM change_heads WHERE id = 1")
        await database.initialize()
        # Then one head is back at seq 0, the second run kept its epoch, and the trigger is back
        assert await scalar(database, "SELECT epoch FROM change_heads WHERE id = 1") == epoch
        assert await scalar(database, "SELECT seq FROM change_heads WHERE id = 1") == 0
        assert await scalar(database, "SELECT count(*) FROM change_heads") == 1
        assert len(str(epoch)) == 36
        assert await scalar(database, "SELECT max(version) FROM ontograph_schema") == 1
        assert (
            await scalar(
                database,
                "SELECT count(*) FROM pg_trigger "
                "WHERE tgrelid = 'ontology_record_versions'::regclass "
                "AND tgname = 'record_versions_change_set'",
            )
            == 1
        )
    finally:
        await database.close()


async def test_one_transaction_is_one_change_set(dataset_lab: None, settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            first = await next_change(
                session,
                "workspace",
                actor="reviewer",
                cause_kind="proposal",
                cause_id="p-1",
                refs={"proposals": ["p-1"]},
            )
            second = await next_change(
                session,
                "jobs",
                actor="reviewer",
                cause_kind="proposal",
                cause_id="p-1",
                refs={"proposals": ["p-2"], "jobs": ["j-1"]},
            )
            record_history(
                session,
                "object",
                "o-1",
                1,
                "created",
                {"id": "o-1"},
                Cause("reviewer", "proposal", "p-1"),
            )
            await session.flush()
        assert first == second
        async with database.sessions() as session:
            row = (
                await session.execute(
                    text("SELECT topics, refs, actor, cause_kind FROM change_sets WHERE seq=:seq"),
                    {"seq": first},
                )
            ).one()
            assert sorted(row.topics) == ["jobs", "records", "workspace"]
            assert row.refs == {"proposals": ["p-1", "p-2"], "jobs": ["j-1"]}
            assert (row.actor, row.cause_kind) == ("reviewer", "proposal")
            stamped = await session.scalar(
                text("SELECT change_seq FROM ontology_record_versions WHERE record_id='o-1'")
            )
            assert stamped == first
    finally:
        await database.close()


async def test_history_without_an_allocation_gets_its_own_change_set(
    dataset_lab: None, settings: Settings
) -> None:
    database = Database(settings)
    try:
        before = await scalar(
            database, "SELECT coalesce(max(seq), 0) FROM change_heads WHERE id = 1"
        )
        async with database.sessions.begin() as session:
            for record in ("o-1", "o-2"):
                record_history(
                    session,
                    "object",
                    record,
                    1,
                    "created",
                    {"id": record},
                    Cause("system", "migration", "type-change"),
                )
            await session.flush()
        async with database.sessions() as session:
            seqs = list(
                await session.scalars(
                    text(
                        "SELECT DISTINCT change_seq FROM ontology_record_versions "
                        "WHERE record_id IN ('o-1', 'o-2')"
                    )
                )
            )
            assert seqs == [int(str(before)) + 1]
            row = (
                await session.execute(
                    text("SELECT topics, cause_kind FROM change_sets WHERE seq=:s"), {"s": seqs[0]}
                )
            ).one()
            assert (row.topics, row.cause_kind) == (["records"], "migration")
    finally:
        await database.close()


async def test_restores_write_history_outside_the_feed(
    dataset_lab: None, settings: Settings
) -> None:
    database = Database(settings)
    try:
        sets = await scalar(database, "SELECT count(*) FROM change_sets")
        async with database.sessions.begin() as session:
            await changes_off(session)
            record_history(
                session,
                "object",
                "o-9",
                1,
                "created",
                {"id": "o-9"},
                Cause("system", "restore", "backup"),
            )
            await session.flush()
        assert (
            await scalar(
                database, "SELECT change_seq FROM ontology_record_versions WHERE record_id='o-9'"
            )
            is None
        )
        assert await scalar(database, "SELECT count(*) FROM change_sets") == sets
    finally:
        await database.close()


async def test_history_stays_append_only(dataset_lab: None, settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            record_history(
                session,
                "object",
                "o-1",
                1,
                "created",
                {"id": "o-1"},
                Cause("reviewer", "proposal", "p-1"),
            )
        with pytest.raises(DBAPIError, match="History rows are immutable"):
            async with database.engine.begin() as connection:
                await connection.execute(text("UPDATE ontology_record_versions SET change_seq = 0"))
    finally:
        await database.close()


async def test_initialize_rebuilds_job_triggers_that_publish_private_jobs(
    settings: Settings,
) -> None:
    database = Database(settings)
    try:
        # Given job triggers that would publish chat and investigate jobs
        async with database.engine.begin() as connection:
            for name, timing in (
                ("jobs_change_set_created", "AFTER INSERT"),
                ("jobs_change_set_status", "AFTER UPDATE OF status"),
            ):
                await connection.execute(
                    text(
                        f"CREATE OR REPLACE TRIGGER {name} {timing} ON jobs FOR EACH ROW "
                        f"WHEN ({PUBLISHING_PRIVATE_JOBS}) EXECUTE FUNCTION harbor_stamp_job()"
                    )
                )
        async with database.sessions() as session:
            stale = list((await session.execute(text(JOB_TRIGGERS))).tuples())
        assert len(stale) == 2 and all("investigate" not in d for _, d in stale)
        # When it is initialized, twice
        await database.initialize()
        await database.initialize()
        # Then both triggers remain, and they keep chat, investigate and admin-test jobs out
        async with database.sessions() as session:
            rebuilt = list((await session.execute(text(JOB_TRIGGERS))).tuples())
        assert [name for name, _ in rebuilt] == [
            "jobs_change_set_created",
            "jobs_change_set_status",
        ]
        for _, definition in rebuilt:
            assert "'chat'" in definition and "'investigate'" in definition
            assert "'admin_test'" in definition
        sets = await scalar(database, "SELECT count(*) FROM change_sets")
        async with database.sessions.begin() as session:
            session.add(JobRow(id="chat-job", user_id="local-developer", kind="chat"))
        assert await scalar(database, "SELECT count(*) FROM change_sets") == sets
    finally:
        await database.close()


async def test_shared_jobs_join_the_feed_and_administrator_jobs_do_not(
    dataset_lab: None, settings: Settings
) -> None:
    database = Database(settings)
    try:
        sets = await scalar(database, "SELECT count(*) FROM change_sets")
        async with database.sessions.begin() as session:
            session.add_all(
                [
                    JobRow(
                        id="shared-job",
                        user_id="local-developer",
                        kind="dataset_preview",
                        payload_json="{}",
                    ),
                    JobRow(
                        id="admin-job",
                        user_id="local-developer",
                        kind="admin_test",
                        payload_json="{}",
                    ),
                ]
            )
        async with database.sessions.begin() as session:
            await session.execute(
                update(JobRow).where(JobRow.id == "admin-job").values(status="completed")
            )
        async with database.sessions() as session:
            rows = list(
                await session.scalars(
                    text("SELECT refs FROM change_sets WHERE 'jobs' = ANY(topics) ORDER BY seq")
                )
            )
            assert rows == [{"jobs": ["shared-job"]}]
            assert await session.scalar(text("SELECT count(*) FROM change_heads")) == 1
        assert await scalar(database, "SELECT count(*) FROM change_sets") == int(str(sets)) + 1
    finally:
        await database.close()
