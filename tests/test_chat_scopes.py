from datetime import UTC, datetime
from typing import Any, Final
from uuid import uuid4

import httpx
import org_fixture
import pytest
from object_set_seed import user_client
from test_objects import seed

from harbor.chat_rows import ConversationRow
from harbor.config import Settings
from harbor.database import Database
from harbor.jobs import claim_job
from harbor.worker import run_worker

pytestmark = pytest.mark.anyio
BASE: Final = "/api/conversations"
RUNNING: Final = {"detail": "This conversation already has a running turn"}
FULL: Final = {"detail": "You have 100 conversations; delete one to start another"}
COLLEAGUE: Final = "second-investigator"


def question(text: str) -> dict[str, Any]:
    return {
        "question": text,
        "mode": "evidence_search",
        "selected_ids": [],
        "request_id": str(uuid4()),
    }


async def conversation(client: httpx.AsyncClient) -> str:
    created = await client.post(BASE, json={})
    assert created.status_code == 201, created.text
    return f"{BASE}/{created.json()['id']}"


async def asked(client: httpx.AsyncClient, url: str, body: dict[str, Any]) -> str:
    sent = await client.post(f"{url}/turns", json=body)
    assert sent.status_code == 202, sent.text
    return sent.json()["id"]


async def turn_ids(client: httpx.AsyncClient, url: str) -> list[str]:
    detail = await client.get(url)
    assert detail.status_code == 200, detail.text
    return [turn["id"] for turn in detail.json()["turns"]]


async def claim(settings: Settings, turn_id: str) -> None:
    database = Database(settings)
    try:
        claimed = await claim_job(database.sessions, settings)
        assert claimed is not None and claimed.id == turn_id
    finally:
        await database.close()


@pytest.mark.parametrize("status", ["queued", "running"])
async def test_a_second_turn_in_the_same_conversation_waits_for_the_running_one(
    client: httpx.AsyncClient, settings: Settings, status: str
) -> None:
    # Given a conversation whose first turn is still queued, or already claimed by the worker.
    await seed(client, settings)
    url = await conversation(client)
    first_question = question("HL-104 manifests")
    first = await asked(client, url, first_question)
    if status == "running":
        await claim(settings, first)
    # When a second question is sent to the same conversation, and the first one is replayed.
    second = await client.post(f"{url}/turns", json=question("Why do the quantities differ?"))
    replayed = await client.post(f"{url}/turns", json=first_question)
    # Then the second is refused, the replay still returns the first turn, and only it is stored.
    assert (second.status_code, second.json()) == (409, RUNNING)
    assert replayed.status_code == 202, replayed.text
    assert replayed.json()["id"] == first
    assert await turn_ids(client, url) == [first]


async def test_a_turn_in_another_conversation_of_the_same_user_is_accepted(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given two conversations of one user, the first with a queued turn.
    await seed(client, settings)
    busy, other = await conversation(client), await conversation(client)
    first = await asked(client, busy, question("HL-104 manifests"))
    # When the same user asks in the other conversation.
    second = await client.post(f"{other}/turns", json=question("Why do the quantities differ?"))
    # Then that turn is queued as well, and each conversation holds its own turn.
    assert second.status_code == 202, second.text
    assert await turn_ids(client, busy) == [first]
    assert await turn_ids(client, other) == [second.json()["id"]]


@pytest.mark.parametrize("ending", ["answered", "cancelled"])
async def test_the_conversation_takes_its_next_turn_once_the_first_has_ended(
    client: httpx.AsyncClient, settings: Settings, ending: str
) -> None:
    # Given a conversation whose first turn the worker answered, or its asker cancelled.
    await seed(client, settings)
    url = await conversation(client)
    first = await asked(client, url, question("HL-104 manifests"))
    if ending == "answered":
        await run_worker(settings, once=True)
    else:
        cancelled = await client.post(f"{url}/turns/{first}/cancel")
        assert cancelled.status_code == 200, cancelled.text
    # When a second question is sent.
    second = await client.post(f"{url}/turns", json=question("Why do the quantities differ?"))
    # Then it is queued after the first.
    assert second.status_code == 202, second.text
    assert second.json()["sequence"] == 2
    assert await turn_ids(client, url) == [first, second.json()["id"]]


async def test_the_conversation_limit_counts_each_account_on_its_own(
    client: httpx.AsyncClient, settings: Settings
) -> None:
    # Given one account with 99 conversations and a colleague with none.
    database = Database(settings)
    try:
        async with database.sessions.begin() as session:
            await org_fixture.add_member(session, COLLEAGUE, "investigator")
            timestamp = datetime.now(UTC)
            session.add_all(
                ConversationRow(
                    id=str(uuid4()),
                    user_id="local-developer",
                    title=f"Conversation {index}",
                    created_at=timestamp,
                    updated_at=timestamp,
                )
                for index in range(99)
            )
    finally:
        await database.close()
    # When the account starts a 100th and a 101st conversation, and then the colleague a first.
    hundredth = await client.post(BASE, json={"title": "Hundredth"})
    refused = await client.post(BASE, json={"title": "One too many"})
    async with user_client(settings, COLLEAGUE) as colleague:
        accepted = await colleague.post(BASE, json={"title": "First of mine"})
        listed = await colleague.get(BASE)
    mine = await client.get(BASE)
    # Then the account gets its 100th but not a 101st, while the colleague, counted on their own,
    # gets a first and sees only it.
    assert hundredth.status_code == 201, hundredth.text
    assert (refused.status_code, refused.json()) == (409, FULL)
    assert mine.status_code == 200, mine.text
    titles = [item["title"] for item in mine.json()]
    assert (len(titles), titles[0]) == (100, "Hundredth")
    assert accepted.status_code == 201, accepted.text
    assert listed.status_code == 200, listed.text
    assert [item["title"] for item in listed.json()] == ["First of mine"]
