from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import type_store, type_violations
from harbor.change_feed import next_change
from harbor.database import now
from harbor.ontology_contracts import TypeChange
from harbor.type_rows import TypeStateRow
from harbor.type_store import KINDS

# One statement per table moves every record of the type and records one history row each.
MIGRATE = """
WITH moved AS (
    UPDATE {table} SET type_version = :version, version = version + 1,
        payload = jsonb_set(
            jsonb_set(payload, '{{type_version}}', to_jsonb(CAST(:version AS integer))),
            '{{version}}', to_jsonb(version + 1)
        )
    WHERE type_id = :type
    RETURNING id, version, payload
)
INSERT INTO ontology_record_versions
    (kind, record_id, version, operation, payload, actor, cause_kind, cause_id, change_seq)
SELECT :kind, id, version, 'updated', payload, :actor, 'proposal', :cause, :seq FROM moved
"""
TABLES = {"object": "ontology_objects", "link": "ontology_links"}


async def require_current_base(session: AsyncSession, change: TypeChange) -> None:
    current = await type_store.latest(session, change.type_kind, change.type_id)
    if (current.version if current else 0) != change.base_version:
        raise HTTPException(409, "Another type change was approved first; propose again")


async def persist_type_change(
    session: AsyncSession, change: TypeChange, proposal_id: str, reviewer: str
) -> None:
    await require_current_base(session, change)
    seq = await next_change(
        session,
        "types",
        actor=reviewer,
        cause_kind="proposal",
        cause_id=proposal_id,
        refs={"types": [change.type_id]},
    )
    if change.after is not None:
        model, _ = KINDS[change.type_kind]
        session.add(
            model(
                id=change.after.id,
                version=change.after.version,
                payload=change.after.model_dump(mode="json"),
            )
        )
        await session.flush()
    if change.status_after is not None and (change.subject == "status" or change.base_version == 0):
        await session.execute(
            insert(TypeStateRow)
            .values(
                type_kind=change.type_kind,
                type_id=change.type_id,
                status=change.status_after,
                revision=1,
                updated_by=reviewer,
            )
            .on_conflict_do_update(
                index_elements=["type_kind", "type_id"],
                set_={
                    "status": change.status_after,
                    "revision": TypeStateRow.revision + 1,
                    "updated_by": reviewer,
                    "updated_at": now(),
                },
            )
        )
    table = TABLES.get(change.type_kind)
    if table is None or change.after is None or change.base_version == 0:
        return
    await next_change(
        session, "records", actor=reviewer, cause_kind="proposal", cause_id=proposal_id
    )
    await session.execute(
        text(MIGRATE.format(table=table)),
        {
            "type": change.type_id,
            "version": change.after.version,
            "kind": change.type_kind,
            "actor": reviewer,
            "cause": proposal_id,
            "seq": seq,
        },
    )
    if change.type_kind == "object":
        await type_violations.recompute_objects(session, type_id=change.type_id)
    else:
        await type_violations.recompute_links(session, type_ids=[change.type_id])


def type_label(change: TypeChange) -> str:
    if change.subject == "status":
        return f"{change.type_kind}:{change.type_id} {change.status_before}→{change.status_after}"
    return f"{change.type_kind}:{change.type_id}:{change.version}"
