import json
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

WORKSPACE_PARTS = frozenset({"proposals", "tasks", "audit", "evidence"})

Topic = Literal["records", "workspace", "jobs", "types", "actions", "triggers"]


async def next_change(
    session: AsyncSession,
    topic: Topic,
    *,
    actor: str,
    cause_kind: str,
    cause_id: str,
    refs: dict[str, list[str]] | None = None,
) -> int | None:
    return await session.scalar(
        text("SELECT harbor_next_change(:topic, :actor, :kind, :id, CAST(:refs AS jsonb))"),
        {
            "topic": topic,
            "actor": actor,
            "kind": cause_kind,
            "id": cause_id,
            "refs": json.dumps(refs) if refs else None,
        },
    )


async def restart_feeds(session: AsyncSession) -> None:
    """Give the feed a new epoch so cursors from before a restore are refused."""
    await session.execute(
        text(
            "INSERT INTO change_heads (id, seq, epoch, cipher_key) "
            "VALUES (1, 0, gen_random_uuid()::text, harbor_cipher_key()) "
            "ON CONFLICT (id) DO UPDATE "
            "SET epoch = EXCLUDED.epoch, cipher_key = EXCLUDED.cipher_key"
        )
    )


async def changes_off(session: AsyncSession) -> None:
    await session.execute(text("SELECT set_config('harbor.changes_off', 'on', true)"))


def workspace_change(
    previous: str | None, current: str, evidence: list[str]
) -> tuple[dict[str, list[str]], str, str, str]:
    """Name what a workspace save changed, so the feed can show each reader only their part."""
    before = json.loads(previous) if previous else {}
    after = json.loads(current)

    def changed(key: str) -> list[str]:
        old = {item["id"]: item for item in before.get(key, [])}
        return [item["id"] for item in after.get(key, []) if old.get(item["id"]) != item]

    known = {item["id"] for item in after.get("proposals", [])}
    tasks = [t if t in known else t.rsplit("-", 1)[0] for t in changed("tasks")]
    proposals = list(dict.fromkeys([*changed("proposals"), *tasks]))
    fields = sorted(
        key for key in after if key not in WORKSPACE_PARTS and before.get(key) != after[key]
    )
    seen = {event["id"] for event in before.get("audit", [])}
    events = [event for event in after.get("audit", []) if event["id"] not in seen]
    actor = events[-1]["actor"] if events else "system"
    merged_before, merged_after = before.get("merges", {}), after.get("merges", {})
    merges = sorted(
        key
        for key in {*merged_before, *merged_after}
        if merged_before.get(key) != merged_after.get(key)
    )
    named = (
        ("proposals", proposals),
        ("evidence", evidence),
        ("fields", fields),
        ("notes", changed("notes")),
        ("hypotheses", changed("hypotheses")),
        ("runs", changed("runs")),
        ("merges", merges),
    )
    refs = {name: values for name, values in named if values}
    if len(proposals) == 1:
        return refs, actor, "proposal", proposals[0]
    return refs, actor, "workspace", events[-1]["operation"] if events else "update"
