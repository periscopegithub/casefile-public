from collections.abc import Callable
from types import ModuleType
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from qa_graph import load_qa_graph
from sqlalchemy.ext.asyncio import AsyncSession

from harbor import chat_routes, import_routes, routes
from harbor.chat_rows import ChatTurnRow
from harbor.config import Settings
from harbor.database import Database, JobRow
from harbor.schemas import Workspace
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
Clients = Callable[[str], httpx.AsyncClient]
BASE: Final = "/api/conversations"
QUESTION: Final = "Who works for Northwind Trading?"
NOT_FOUND: Final = {"detail": "Conversation turn not found"}


@pytest.fixture
async def qa_fixture(settings: Settings, org: org_fixture.Org) -> None:
    await load_qa_graph(settings)


def narrowed_while_waiting(
    monkeypatch: pytest.MonkeyPatch,
    module: ModuleType,
    settings: Settings,
    team: str,
    *sources: str,
) -> None:
    """Commit the access change once the route holds the lock, as if it came during the wait."""
    locked = module.load_workspace

    async def waited(session: AsyncSession, *args: Any, **kwargs: Any) -> Workspace:
        workspace = await locked(session, *args, **kwargs)
        if kwargs.get("locked"):
            database = Database(settings)
            try:
                async with database.sessions.begin() as writer:
                    for source in sources:
                        await org_fixture.revoke_source(writer, team, source)
            finally:
                await database.close()
        return workspace

    monkeypatch.setattr(module, "load_workspace", waited)


async def answered(
    settings: Settings, client: httpx.AsyncClient
) -> tuple[str, dict[str, Any], str]:
    created = await client.post(BASE, json={})
    assert created.status_code == 201, created.text
    url = f"{BASE}/{created.json()['id']}"
    body = {"question": QUESTION, "mode": "evidence_search", "request_id": str(uuid4())}
    sent = await client.post(f"{url}/turns", json=body)
    assert sent.status_code == 202, sent.text
    await run_worker(settings, once=True)
    return url, body, sent.json()["id"]


async def turn_state(settings: Settings, turn_id: str) -> tuple[list[str], str]:
    database = Database(settings)
    try:
        async with database.sessions() as session:
            turn = await session.get(ChatTurnRow, turn_id)
            job = await session.get(JobRow, turn_id)
            assert turn is not None and job is not None
            return list(turn.retrieved_evidence_ids or []), job.status
    finally:
        await database.close()


async def shown_turns(client: httpx.AsyncClient, url: str) -> list[str]:
    detail = await client.get(url)
    assert detail.status_code == 200, detail.text
    return [turn["id"] for turn in detail.json()["turns"]]


async def test_a_search_started_while_evidence_access_goes_is_refused_after_the_lock(
    settings: Settings, client_as: Clients, qa_fixture: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given ana, whose Team reads the fixture's CNB and SPF evidence
    ana = client_as("ana")
    assert (await ana.get("/api/search", params={"q": "Northwind"})).json()

    # When both sources are taken from her Team while her search waits for the workspace lock
    narrowed_while_waiting(
        monkeypatch, routes, settings, "T0003", "seed-cnb-surveillance", "seed-spf"
    )
    started = await ana.post("/api/runs", json={"question": QUESTION, "mode": "evidence_search"})

    # Then the search is refused as one with no evidence to search, because the check reads her
    # access as it stands once the lock is hers
    assert started.status_code == 409, started.text
    assert started.json() == {"detail": "Import synthetic evidence first"}


async def test_an_import_rollback_is_refused_when_its_source_goes_while_it_waits_for_the_lock(
    settings: Settings, client_as: Clients, org: org_fixture.Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given the seed import, staged by local-developer and approved by gil, whose values carry
    # the seed sources
    developer = client_as("local-developer")
    preview = await developer.post("/api/imports/preview")
    assert preview.status_code == 200, preview.text
    batch = preview.json()
    approved = await client_as("gil").post(
        f"/api/imports/{batch['id']}/approve",
        json={
            "expected_version": batch["expected_version"],
            "source_sha256": batch["source_sha256"],
            "acknowledged": True,
        },
    )
    assert approved.status_code == 200, approved.text

    # And gil, whose Team reads ICA, one of the seed sources, through a grant
    assert "seed-ica" in org.users["gil"].readable

    # When that grant goes while gil's rollback waits for the workspace lock
    narrowed_while_waiting(monkeypatch, import_routes, settings, "T0005", "seed-ica")
    rolled_back = await client_as("gil").post(
        f"/api/imports/{batch['id']}/rollback",
        json={
            "expected_version": approved.json()["expected_version"],
            "source_sha256": batch["source_sha256"],
            "acknowledged": True,
        },
    )

    # Then the batch is not found for him, and it stays imported
    assert rolled_back.status_code == 404, rolled_back.text
    assert rolled_back.json() == {"detail": "Import batch not found"}
    listed = await developer.get("/api/imports")
    assert [b["status"] for b in listed.json() if b["id"] == batch["id"]] == ["approved"]


async def test_a_replayed_turn_is_judged_with_the_access_after_the_lock(
    settings: Settings, client_as: Clients, qa_fixture: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given ana's answered turn, which read SPF's E1
    ana = client_as("ana")
    url, body, turn = await answered(settings, ana)
    assert "E1" in (await turn_state(settings, turn))[0]
    assert await shown_turns(ana, url) == [turn]

    # When SPF is taken from her Team while her replay of the same request waits for the lock
    narrowed_while_waiting(monkeypatch, chat_routes, settings, "T0003", "seed-spf")
    replayed = await ana.post(f"{url}/turns", json=body)

    # Then the replay finds no turn
    assert replayed.status_code == 404, replayed.text
    assert replayed.json() == NOT_FOUND


async def test_an_edited_turn_is_judged_with_the_access_after_the_lock(
    settings: Settings, client_as: Clients, qa_fixture: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given ana's answered turn, which read SPF's E1
    ana = client_as("ana")
    url, _, turn = await answered(settings, ana)
    assert "E1" in (await turn_state(settings, turn))[0]

    # When SPF is taken from her Team while her edit of that turn waits for the lock
    narrowed_while_waiting(monkeypatch, chat_routes, settings, "T0003", "seed-spf")
    edited = await ana.post(
        f"{url}/turns",
        json={
            "question": "Who else works for Northwind Trading?",
            "mode": "evidence_search",
            "request_id": str(uuid4()),
            "source_turn_id": turn,
            "source_relation": "edit",
        },
    )

    # Then the turn it edits is not found, no new turn is queued, and the edited turn keeps its
    # place only as the hidden-turn notice
    assert edited.status_code == 404, edited.text
    assert edited.json() == NOT_FOUND
    detail = await ana.get(url)
    assert detail.status_code == 200, detail.text
    assert detail.json()["turns"] == [
        {"id": turn, "sequence": 1, "hidden": True, "notice": "This turn is no longer available."}
    ]


async def test_a_cancelled_turn_is_judged_with_the_access_after_the_lock(
    settings: Settings, client_as: Clients, qa_fixture: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Given ana's answered turn, which read SPF's E1
    ana = client_as("ana")
    url, _, turn = await answered(settings, ana)
    retrieved, status = await turn_state(settings, turn)
    assert "E1" in retrieved and status == "completed"

    # When SPF is taken from her Team while her cancel of that turn waits for the lock
    narrowed_while_waiting(monkeypatch, chat_routes, settings, "T0003", "seed-spf")
    cancelled = await ana.post(f"{url}/turns/{turn}/cancel")

    # Then the turn is not found, and its job is unchanged
    assert cancelled.status_code == 404, cancelled.text
    assert cancelled.json() == NOT_FOUND
    assert (await turn_state(settings, turn))[1] == "completed"
