from typing import Final

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from harbor import (
    action_rows,
    ai_events,
    analytical_rows,
    change_rows,
    chat_rows,
    dashboard_rows,
    dataset_rows,
    graph_views,
    import_rows,
    object_set_rows,
    ontology_history,
    ontology_rows,
    ontology_type_guard,
    org_rows,
    pipeline_rows,
    plugin_switch_rows,
    quality_rows,
    summary_rows,
    trigger_rows,
    type_rows,
)
from harbor.database import Base

LATEST: Final = 1
# create_all builds only the tables whose modules are imported, so every table module is named.
TABLE_MODULES: Final = (
    action_rows,
    ai_events,
    analytical_rows,
    change_rows,
    chat_rows,
    dashboard_rows,
    dataset_rows,
    graph_views,
    import_rows,
    object_set_rows,
    ontology_rows,
    org_rows,
    pipeline_rows,
    plugin_switch_rows,
    quality_rows,
    summary_rows,
    trigger_rows,
    type_rows,
)
FUNCTIONS: Final = (
    change_rows.CIPHER_KEY,
    change_rows.NEXT_CHANGE,
    change_rows.STAMP_HISTORY,
    change_rows.STAMP_JOB,
    ontology_type_guard.REFUSE_CHANGE,
    ontology_history.REFUSE_CHANGE,
    action_rows.REFUSE_CHANGE,
    trigger_rows.REFUSE_CHANGE,
    org_rows.REFUSE_CHANGE,
    ontology_rows.CHECK_PROPERTY_SOURCES,
)


def refusals(name: str, function: str, tables: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        statement
        for table in tables
        for statement in (
            f"CREATE OR REPLACE TRIGGER {name}_immutable BEFORE UPDATE OR DELETE "
            f"ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()",
            f"CREATE OR REPLACE TRIGGER {name}_not_truncated BEFORE TRUNCATE "
            f"ON {table} FOR EACH STATEMENT EXECUTE FUNCTION {function}()",
        )
    )


TRIGGERS: Final = (
    *refusals(
        "type_versions",
        "refuse_type_version_change",
        ontology_type_guard.GUARDED + type_rows.GUARDED,
    ),
    *refusals("record_versions", "refuse_record_version_change", ("ontology_record_versions",)),
    "CREATE OR REPLACE TRIGGER record_versions_change_set BEFORE INSERT "
    "ON ontology_record_versions FOR EACH ROW WHEN (NEW.change_seq IS NULL) "
    "EXECUTE FUNCTION harbor_stamp_history()",
    *refusals("action_types", "refuse_action_type_change", action_rows.GUARDED),
    *refusals("trigger_history", "refuse_trigger_history_change", trigger_rows.GUARDED),
    *refusals("admin_events", "refuse_admin_event_change", org_rows.GUARDED),
    "CREATE OR REPLACE TRIGGER jobs_change_set_created AFTER INSERT ON jobs "
    f"FOR EACH ROW WHEN ({change_rows.PRIVATE_JOBS}) EXECUTE FUNCTION harbor_stamp_job()",
    "CREATE OR REPLACE TRIGGER jobs_change_set_status AFTER UPDATE OF status ON jobs "
    f"FOR EACH ROW WHEN ({change_rows.PRIVATE_JOBS} AND OLD.status IS DISTINCT FROM NEW.status "
    "AND NEW.status <> 'running') "
    "EXECUTE FUNCTION harbor_stamp_job()",
    ontology_rows.PROPERTY_SOURCES_TRIGGER,
)
HEAD: Final = (
    "INSERT INTO change_heads (id, seq, epoch, cipher_key) "
    "VALUES (1, 0, gen_random_uuid()::text, harbor_cipher_key()) ON CONFLICT DO NOTHING"
)
MARKER: Final = (
    "CREATE TABLE IF NOT EXISTS ontograph_schema (version INTEGER PRIMARY KEY, "
    "applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
)
MARK: Final = "INSERT INTO ontograph_schema (version) VALUES (:version) ON CONFLICT DO NOTHING"


async def apply_baseline(connection: AsyncConnection) -> None:
    """Every statement is idempotent: initialize reruns the whole baseline on each start."""
    await connection.run_sync(Base.metadata.create_all)
    for statement in (*FUNCTIONS, *TRIGGERS, HEAD, MARKER):
        await connection.execute(text(statement))
    await connection.execute(text(MARK), {"version": LATEST})
