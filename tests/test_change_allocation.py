from uuid import uuid4

import anyio
import httpx
import pytest
from sqlalchemy import text
from trigger_support import FLAG
from type_change_support import (
    BASE,
    approved,
    case_version,
    definition,
    review,
    shipping,
    with_property,
)

from harbor.change_feed import next_change
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.jobs import claim_job
from harbor.maintenance import export_backup, import_backup
from harbor.store import load_workspace

pytestmark = pytest.mark.anyio
_ = shipping
INCOTERM = {"name": "incoterm", "label": "Incoterm", "kind": "text", "nullable": True}


async def change_sets(settings: Settings) -> list[dict[str, object]]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            rows = await session.execute(
                text(
                    "SELECT seq, topics, refs, actor, cause_kind, cause_id FROM change_sets "
                    "ORDER BY seq"
                )
            )
            return [dict(row._mapping) for row in rows]
    finally:
        await database.close()


async def propose_task(client: httpx.AsyncClient, title: str) -> str:
    response = await client.post(
        f"{BASE}/proposals",
        json={
            "title": title,
            "action": "create_task",
            "expected_version": await case_version(client),
            "idempotency_key": str(uuid4()),
            "evidence_ids": [],
        },
    )
    assert response.status_code == 200, response.text
    return str(response.json()["id"])


async def test_each_write_request_is_one_change_set(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a workspace with some history already
    before = await change_sets(settings)
    # When a task is proposed and then approved
    proposal = await propose_task(client, "Check the manifest")
    after_propose = await change_sets(settings)
    assert (await review(client, proposal)).status_code == 200
    after_review = await change_sets(settings)
    # Then each request added exactly one change set naming the proposal and its own actor:
    # the proposer, then the approver who decided it
    assert len(after_propose) == len(before) + 1
    assert len(after_review) == len(after_propose) + 1
    for entry, actor in ((after_propose[-1], "local-developer"), (after_review[-1], "approver")):
        assert entry["topics"] == ["workspace"]
        assert entry["refs"] == {"proposals": [proposal]}
        assert (entry["actor"], entry["cause_kind"], entry["cause_id"]) == (
            actor,
            "proposal",
            proposal,
        )
    # And reading the workspace records nothing
    assert (await client.get(f"{BASE}/workspace")).status_code == 200
    assert len(await change_sets(settings)) == len(after_review)


async def test_a_type_migration_is_one_change_set(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    before = await change_sets(settings)
    proposal = await approved(client, after=definition(properties=[*with_property(0), INCOTERM]))
    added = (await change_sets(settings))[len(before) + 1 :]
    assert len(added) == 1
    assert sorted(added[0]["topics"]) == ["records", "types", "workspace"]  # type: ignore[arg-type]
    assert added[0]["cause_id"] == proposal["id"]
    database = Database(settings)
    try:
        async with database.sessions() as session:
            seqs = list(
                await session.scalars(
                    text(
                        "SELECT DISTINCT change_seq FROM ontology_record_versions "
                        "WHERE cause_id = :cause"
                    ),
                    {"cause": proposal["id"]},
                )
            )
    finally:
        await database.close()
    assert seqs == [added[0]["seq"]]


async def test_jobs_join_the_feed_but_private_jobs_do_not(
    shipping: None, settings: Settings
) -> None:
    database = Database(settings)
    try:
        before = len(await change_sets(settings))
        async with database.sessions.begin() as session:
            for job_id, kind in (
                ("job-preview", "dataset_preview"),
                ("job-chat", "chat"),
                ("job-investigate", "investigate"),
                ("job-admin-test", "admin_test"),
            ):
                await session.execute(
                    text(
                        "INSERT INTO jobs (id, user_id, kind, status, payload_json, created_at, "
                        "lease_token, attempts) VALUES "
                        "(:id, 'local-developer', :kind, 'queued', '{}', now(), '', 0)"
                    ),
                    {"id": job_id, "kind": kind},
                )
        async with database.sessions.begin() as session:
            await session.execute(text("UPDATE jobs SET status = 'running'"))
        async with database.sessions.begin() as session:
            await session.execute(text("UPDATE jobs SET lease_token = 'x'"))
    finally:
        await database.close()
    added = (await change_sets(settings))[before:]
    # Creation is a change; a claim (running) holds the job without the workspace and is not.
    assert [(e["topics"], e["refs"]) for e in added] == [(["jobs"], {"jobs": ["job-preview"]})]


async def test_change_sets_follow_commit_order(shipping: None, settings: Settings) -> None:
    database = Database(settings)
    try:
        result: dict[str, int | None] = {}

        async def second() -> None:
            async with database.sessions.begin() as session:
                result["seq"] = await next_change(
                    session, "workspace", actor="b", cause_kind="test", cause_id="second"
                )

        async with database.sessions() as first_session:
            first_tx = await first_session.begin()
            first = await next_change(
                first_session, "workspace", actor="a", cause_kind="test", cause_id="first"
            )
            with anyio.fail_after(10):
                async with anyio.create_task_group() as group:
                    group.start_soon(second)
                    await anyio.sleep(0.3)
                    # The second writer waits for the first to commit before taking a number.
                    waited = "seq" not in result
                    await first_tx.commit()
        assert waited
        assert first is not None and result["seq"] == first + 1
    finally:
        await database.close()


async def test_a_change_number_waits_for_the_workspace_lock(
    shipping: None, settings: Settings
) -> None:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            before = await session.scalar(text("SELECT seq FROM change_heads WHERE id = 1"))
        result: dict[str, int | None] = {}

        async def numbered() -> None:
            async with database.sessions.begin() as session:
                result["seq"] = await next_change(
                    session, "workspace", actor="b", cause_kind="test", cause_id="waiting"
                )

        # Given a writer that holds the workspace row but has no change number yet
        async with database.sessions() as holder:
            held = await holder.begin()
            await load_workspace(holder, locked=True, ontology=False)
            with anyio.fail_after(10):
                async with anyio.create_task_group() as group:
                    # When another writer asks for a number while the row is held
                    group.start_soon(numbered)
                    await anyio.sleep(0.3)
                    waited = "seq" not in result
                    await held.commit()
        # Then it waited, and took the next number once the holder committed
        assert waited
        assert before is not None and result["seq"] == before + 1
    finally:
        await database.close()


async def test_every_topic_advances_the_one_head(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given the feed so far
    before = await change_sets(settings)
    # When a task is proposed, an action type saved and a job queued
    await propose_task(client, "Check the manifest")
    saved = await client.post(
        f"{BASE}/action-types/flag_shipment/versions",
        json={"request_id": "save-0001", "definition": FLAG},
    )
    assert saved.status_code == 201, saved.text
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            session.add(JobRow(id="job-preview", user_id="local-developer", kind="dataset_preview"))
        async with database.sessions() as session:
            heads = [
                tuple(r) for r in await session.execute(text("SELECT id, seq FROM change_heads"))
            ]
    finally:
        await database.close()
    # Then each write took the next number from the one head
    added = (await change_sets(settings))[len(before) :]
    seqs = [int(str(e["seq"])) for e in added]
    assert seqs == list(range(seqs[0], seqs[0] + 3))
    assert [sorted(e["topics"]) for e in added] == [  # type: ignore[arg-type]
        ["workspace"],
        ["actions", "workspace"],
        ["jobs"],
    ]
    assert heads == [(1, seqs[-1])]


async def test_parallel_approvals_get_consecutive_numbers(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    proposals = [await propose_task(client, f"Task {n}") for n in range(10)]
    before = len(await change_sets(settings))

    async def approve(proposal: str) -> None:
        response = await review(client, proposal)
        assert response.status_code in {200, 409}, response.text

    async with anyio.create_task_group() as group:
        for proposal in proposals:
            group.start_soon(approve, proposal)
    added = (await change_sets(settings))[before:]
    seqs = [int(str(e["seq"])) for e in added]
    assert seqs == list(range(seqs[0], seqs[0] + len(seqs)))
    named = [p for e in added for p in e["refs"].get("proposals", [])]  # type: ignore[union-attr]
    assert len(named) == len(set(named))


async def test_restore_restarts_the_feed(shipping: None, settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            epoch = await session.scalar(text("SELECT epoch FROM change_heads WHERE id = 1"))
    finally:
        await database.close()
    archive = settings.data_dir / "feed-backup.json"
    await export_backup(settings, archive)
    restored = settings.model_copy(update={"database_schema": settings.database_schema + "_r"})
    admin = Database(Settings())
    async with admin.engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{restored.database_schema}"'))
    try:
        await import_backup(restored, archive)
        database = Database(restored)
        try:
            async with database.sessions() as session:
                head = (
                    await session.execute(text("SELECT seq, epoch FROM change_heads WHERE id = 1"))
                ).one()
                assert head.seq == 0 and head.epoch != epoch
                assert await session.scalar(text("SELECT count(*) FROM change_sets")) == 0
                assert (
                    await session.scalar(
                        text(
                            "SELECT count(*) FROM ontology_record_versions "
                            "WHERE change_seq IS NOT NULL"
                        )
                    )
                    == 0
                )
        finally:
            await database.close()
    finally:
        async with admin.engine.begin() as connection:
            await connection.execute(text(f'DROP SCHEMA "{restored.database_schema}" CASCADE'))
        await admin.close()


async def test_lapsed_jobs_that_fail_during_a_claim_reach_the_feed(
    shipping: None, settings: Settings
) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await session.execute(
                text(
                    "INSERT INTO jobs (id, user_id, kind, status, payload_json, created_at, "
                    "lease_until, lease_token, attempts) VALUES ('job-lapsed', 'local-developer', "
                    "'dataset_preview', 'running', '{}', now(), now() - interval '1 hour', 'old', "
                    ":attempts)"
                ),
                {"attempts": settings.job_max_attempts},
            )
        before = len(await change_sets(settings))
        await claim_job(database.sessions, settings)
    finally:
        await database.close()
    added = (await change_sets(settings))[before:]
    assert [(e["topics"], e["refs"]) for e in added] == [(["jobs"], {"jobs": ["job-lapsed"]})]
