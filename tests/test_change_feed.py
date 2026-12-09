from collections.abc import AsyncIterator
from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from type_change_support import (
    BASE,
    SECRET,
    SECRET_SOURCE,
    case_version,
    hide_secret_shipment,
    review,
    shipping,
)

from harbor.change_feed import restart_feeds
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.ontology_contracts import ObjectRecord, SourceReference
from harbor.ontology_writes import Cause, create_objects
from harbor.org_store import ROOT, create_user

pytestmark = pytest.mark.anyio
_ = shipping


@pytest.fixture
async def investigator(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, "investigator") as other:
        yield other


@pytest.fixture
async def reader(shipping: None, settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """A user whose read-only Team reads only its own source, so none of the shipping data."""
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            team = await org_fixture.add_team(
                session, ROOT.id, "Readers", "Test", "Test", "read", readers=()
            )
            await create_user(
                session,
                org_fixture.ACTOR,
                staff_id="reader",
                display_name="reader",
                team_id=team.id,
            )
    finally:
        await database.close()
    async with user_client(settings, "reader") as other:
        yield other


async def feed(client: httpx.AsyncClient, query: str = "") -> dict:
    response = await client.get(f"{BASE}/changes{query}")
    assert response.status_code == 200, response.text
    return response.json()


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


async def add_secret_shipment(settings: Settings) -> None:
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            reference = SourceReference(
                evidence_id="E2",
                version=1,
                sha256=SECRET.sha256,
                locator=SECRET.locator,
                quote="HL-4 received 150 crates",
            )
            await create_objects(
                session,
                [ObjectRecord(id="S5", type_id="shipment", name="HL-5", source=reference)],
                Cause("informant", "import", "batch-secret", SECRET_SOURCE),
            )
    finally:
        await database.close()


async def test_a_reader_resumes_after_their_cursor(
    shipping: None, client: httpx.AsyncClient
) -> None:
    # Given a reader at the head of the feed
    start = await feed(client)
    assert start["entries"] == []
    # When a task is proposed and approved
    proposal = await propose_task(client, "Check the manifest")
    assert (await review(client, proposal)).status_code == 200
    # Then the next read returns both changes, oldest first, without sequence numbers
    page = await feed(client, f"?after={start['cursor']}")
    assert [e["proposals"] for e in page["entries"]] == [[proposal], [proposal]]
    assert all(e["topics"] == ["workspace"] for e in page["entries"])
    assert all("seq" not in e for e in page["entries"])
    assert page["entries"][0]["cause"] == {"kind": "proposal", "id": proposal}
    # And reading again from the new cursor returns nothing
    assert (await feed(client, f"?after={page['cursor']}"))["entries"] == []


async def test_history_pages_newest_first(shipping: None, client: httpx.AsyncClient) -> None:
    proposals = [await propose_task(client, f"Task {n}") for n in range(3)]
    newest = await feed(client, "?before=head&limit=2")
    assert [e["proposals"] for e in newest["entries"]] == [[proposals[2]], [proposals[1]]]
    older = await feed(client, f"?before={newest['older']}&limit=2")
    assert older["entries"][0]["proposals"] == [proposals[0]]


async def test_hidden_changes_leave_an_uncleared_reader_unchanged(
    shipping: None,
    client: httpx.AsyncClient,
    investigator: httpx.AsyncClient,
    settings: Settings,
) -> None:
    # Given a secret shipment the investigator cannot see
    await hide_secret_shipment(settings)
    start = await feed(investigator)
    developer_start = await feed(client)
    before = (await investigator.get(f"{BASE}/changes?after={start['cursor']}")).json()
    # When an import adds another shipment cited only by the secret evidence
    await add_secret_shipment(settings)
    after = (await investigator.get(f"{BASE}/changes?after={start['cursor']}")).json()
    # Then the investigator reads the same entries; cursors never repeat, so they say nothing
    assert after["entries"] == before["entries"]
    assert after["more"] == before["more"]
    assert (await investigator.get(f"{BASE}/objects/S5")).status_code == 404
    # And the cleared developer sees the new shipment
    page = await feed(client, f"?after={developer_start['cursor']}")
    records = [r for e in page["entries"] for r in e["records"]]
    assert {"kind": "object", "id": "S5", "operation": "created"} in records
    assert page["entries"][-1]["cause"] == {"kind": "import", "id": "batch-secret"}


async def test_every_user_sees_editor_topics(
    shipping: None, client: httpx.AsyncClient, reader: httpx.AsyncClient
) -> None:
    # Given a reader whose Team reads none of the case's sources, and a developer, at the head
    start = await feed(reader)
    developer_start = await feed(client)
    # When the developer saves an action-type version
    saved = await client.post(
        f"{BASE}/action-types/flag_shipment/versions",
        json={
            "request_id": "save-0001",
            "definition": {
                "id": "flag_shipment",
                "version": 1,
                "label": "Flag shipment",
                "description": "",
                "parameters": [{"name": "title", "label": "Title", "kind": "text"}],
                "edits": [{"op": "create_task", "title": "$title"}],
                "review": "automatic",
                "evidence": {"min_sources": 0, "quote_required": False},
            },
        },
    )
    assert saved.status_code == 201, saved.text
    # Then both feeds hold the actions entry, since definitions are visible to every user (D11)
    assert [
        e["topics"] for e in (await feed(client, f"?after={developer_start['cursor']}"))["entries"]
    ] == [["actions"]]
    assert [e["topics"] for e in (await feed(reader, f"?after={start['cursor']}"))["entries"]] == [
        ["actions"]
    ]


async def test_bad_and_stale_cursors_are_refused(
    shipping: None, client: httpx.AsyncClient, settings: Settings
) -> None:
    start = await feed(client)
    assert (await client.get(f"{BASE}/changes?after=nonsense")).status_code == 422
    forged = start["cursor"].split(":")[0] + ":ffffffffffffffff"
    assert (await client.get(f"{BASE}/changes?after={forged}")).status_code == 422
    assert (
        await client.get(f"{BASE}/changes?after={start['cursor']}&before=head")
    ).status_code == 422
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await restart_feeds(session)
    finally:
        await database.close()
    stale = await client.get(f"{BASE}/changes?after={start['cursor']}")
    assert stale.status_code == 410
    assert stale.json()["detail"] == "The change feed restarted; reload"


async def test_job_changes_follow_the_jobs_list(
    shipping: None, client: httpx.AsyncClient, reader: httpx.AsyncClient, settings: Settings
) -> None:
    # Given a reader whose Team reads none of the case's sources, and a developer, at the head
    start = await feed(reader)
    developer_start = await feed(client)
    # When two previews with no stored subject the reader can see, and another user's chat job,
    # are queued
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            for job_id, kind in (
                ("job-dataset", "dataset_preview"),
                ("job-preview", "summary_preview"),
                ("job-chat", "chat"),
            ):
                session.add(JobRow(id=job_id, user_id="local-developer", kind=kind))
    finally:
        await database.close()
    # Then the developer's feed names both previews, as her jobs list does, and never the chat job
    developer = await feed(client, f"?after={developer_start['cursor']}")
    assert [e["jobs"] for e in developer["entries"]] == [["job-dataset", "job-preview"]]
    assert all(e["topics"] == ["jobs"] for e in developer["entries"])
    listed = (await client.get(f"{BASE}/jobs")).json()
    assert sorted(job["id"] for job in listed) == ["job-dataset", "job-preview"]
    # And the reader's feed names exactly the jobs her jobs list shows: none, since each preview
    # follows a subject she can't see (D-8)
    assert (await reader.get(f"{BASE}/jobs")).json() == []
    assert (await feed(reader, f"?after={start['cursor']}"))["entries"] == []
