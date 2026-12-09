import json
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import anyio
import httpx
import org_fixture
import pytest
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from object_set_seed import user_client
from pydantic import SecretStr
from test_change_feed import add_secret_shipment
from test_preproduction_gate import preproduction, request
from type_change_support import BASE, case_version, hide_secret_shipment, shipping

from harbor import change_routes
from harbor.config import Settings
from harbor.database import Database
from harbor.main import create_app
from harbor.preproduction_middleware import PreproductionMiddleware

pytestmark = pytest.mark.anyio
_ = shipping


@pytest.fixture(autouse=True)
def quick_heartbeat(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(change_routes, "HEARTBEAT", 1.0)


@pytest.fixture
async def investigator(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with user_client(settings, "investigator") as other:
        yield other


@pytest.fixture
async def one_app(settings: Settings) -> AsyncIterator[tuple[httpx.AsyncClient, httpx.AsyncClient]]:
    token = f"investigator-{uuid4().hex}"
    config = settings.model_copy(update={"development_users": {"investigator": SecretStr(token)}})
    app = create_app(config)
    transport = httpx.ASGITransport(app=app)
    developer = settings.development_token.get_secret_value()
    async with app.router.lifespan_context(app):
        async with (
            httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {developer}"},
            ) as first,
            httpx.AsyncClient(
                transport=transport,
                base_url="http://testserver",
                headers={"Authorization": f"Bearer {token}"},
            ) as second,
        ):
            yield first, second


async def cursor(client: httpx.AsyncClient) -> str:
    return str((await client.get(f"{BASE}/changes")).json()["cursor"])


async def listen(client: httpx.AsyncClient, after: str, seconds: float, **extra: int) -> str:
    query = "&".join(f"{k}={v}" for k, v in {"max_seconds": seconds, **extra}.items())
    response = await client.get(f"{BASE}/changes/stream?after={after}&{query}", timeout=30)
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return response.text


def events(text: str) -> list[tuple[str, str]]:
    lines = text.splitlines()
    return [
        (line.removeprefix("event: "), following.removeprefix("data: "))
        for line, following in zip(lines, lines[1:], strict=False)
        if line.startswith("event: ") and following.startswith("data: ")
    ]


async def propose(client: httpx.AsyncClient, title: str) -> str:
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


async def test_changes_arrive_live_in_order(shipping: None, client: httpx.AsyncClient) -> None:
    start = await cursor(client)
    received: dict[str, str] = {}

    async def stream() -> None:
        received["text"] = await listen(client, start, 3.5)

    async with anyio.create_task_group() as group:
        group.start_soon(stream)
        await anyio.sleep(0.3)
        await propose(client, "First")
        await propose(client, "Second")
    text = received["text"]
    changes = [line for line in text.splitlines() if line.startswith("event: change")]
    assert len(changes) == 2
    assert "event: cursor" in text
    assert text.count(": heartbeat") == 3
    assert text.rstrip().endswith("data: {}") and "event: reconnect" in text


async def test_one_change_reaches_every_open_stream(
    shipping: None, one_app: tuple[httpx.AsyncClient, httpx.AsyncClient]
) -> None:
    # Given the developer and the investigator streaming through one app, so through one hub
    readers = dict(zip(("developer", "investigator"), one_app, strict=True))
    starts = {name: await cursor(reader) for name, reader in readers.items()}
    received: dict[str, str] = {}

    async def stream(name: str) -> None:
        received[name] = await listen(readers[name], starts[name], 2.5)

    # When the developer proposes one task
    async with anyio.create_task_group() as group:
        for name in readers:
            group.start_soon(stream, name)
        await anyio.sleep(0.3)
        proposal = await propose(readers["developer"], "Shared")

    # Then that one change reaches both streams
    for name in readers:
        changes = [json.loads(data) for kind, data in events(received[name]) if kind == "change"]
        assert [change["proposals"] for change in changes] == [[proposal]], name


async def test_a_streamed_cursor_resumes_the_page_feed(
    shipping: None, client: httpx.AsyncClient
) -> None:
    # Given a stream, opened at a page cursor, that delivered one change
    start = await cursor(client)
    received: dict[str, str] = {}

    async def stream() -> None:
        received["text"] = await listen(client, start, 2.5)

    async with anyio.create_task_group() as group:
        group.start_soon(stream)
        await anyio.sleep(0.3)
        streamed = await propose(client, "Streamed")
    found = events(received["text"])
    assert [json.loads(data)["proposals"] for kind, data in found if kind == "change"] == [
        [streamed]
    ]
    resume = [json.loads(data)["cursor"] for kind, data in found if kind == "cursor"][-1]

    # When the page feed resumes from the stream's last cursor, before and after another change
    unchanged = await client.get(f"{BASE}/changes?after={resume}")
    following = await propose(client, "Paged")
    page = await client.get(f"{BASE}/changes?after={resume}")

    # Then nothing repeats, and only the later change follows
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["entries"] == []
    assert page.status_code == 200, page.text
    assert [e["proposals"] for e in page.json()["entries"]] == [[following]]


def shape(text: str) -> list[str]:
    """The stream with cursor values blanked: cursors are random, so only the events can differ."""
    return [re.sub(r'"cursor": "[^"]+"', '"cursor": "…"', line) for line in text.splitlines()]


async def test_hidden_changes_do_not_reach_an_uncleared_stream(
    shipping: None, investigator: httpx.AsyncClient, settings: Settings
) -> None:
    await hide_secret_shipment(settings)
    start = await cursor(investigator)
    quiet = await listen(investigator, start, 2.5)
    received: dict[str, str] = {}

    async def stream() -> None:
        received["text"] = await listen(investigator, start, 2.5)

    async with anyio.create_task_group() as group:
        group.start_soon(stream)
        await anyio.sleep(0.5)
        await add_secret_shipment(settings)
    assert shape(received["text"]) == shape(quiet)
    assert "event: change" not in quiet


async def test_a_member_who_loses_access_is_disconnected(
    shipping: None, investigator: httpx.AsyncClient, settings: Settings
) -> None:
    start = await cursor(investigator)
    received: dict[str, str] = {}

    async def stream() -> None:
        received["text"] = await listen(investigator, start, 5)

    async with anyio.create_task_group() as group:
        group.start_soon(stream)
        await anyio.sleep(0.3)
        database = Database(settings)
        try:
            async with database.sessions.begin() as session:
                await org_fixture.revoke_member(session, "investigator")
        finally:
            await database.close()
    assert "event: closed" in received["text"]
    assert "event: reconnect" not in received["text"]


async def test_a_fourth_stream_is_refused(shipping: None, client: httpx.AsyncClient) -> None:
    start = await cursor(client)
    async with anyio.create_task_group() as group:
        for _ in range(3):
            group.start_soon(listen, client, start, 2.0)
        await anyio.sleep(0.5)
        refused = await client.get(f"{BASE}/changes/stream?after={start}&max_seconds=1")
        assert refused.status_code == 429
        assert refused.json()["detail"] == "Too many live connections"


async def test_streams_refuse_bad_cursors(shipping: None, client: httpx.AsyncClient) -> None:
    assert (await client.get(f"{BASE}/changes/stream?after=nonsense")).status_code == 422
    assert (await client.get(f"{BASE}/changes/stream")).status_code == 422


async def test_the_preproduction_middleware_passes_heartbeats_through(tmp_path: Path) -> None:
    settings = preproduction(tmp_path)

    async def beats() -> AsyncIterator[str]:
        yield ": heartbeat\n\n"
        await anyio.sleep(30)

    inner = FastAPI()

    @inner.get("/api/stream")
    async def route() -> StreamingResponse:
        return StreamingResponse(beats(), media_type="text/event-stream")

    app = PreproductionMiddleware(inner, settings)
    scope = dict(request(settings.preproduction_origin).scope)
    scope.update({"method": "GET", "path": "/api/stream", "raw_path": b"/api/stream"})
    first: dict[str, float] = {}
    started = time.monotonic()

    async def receive() -> dict[str, object]:
        await anyio.sleep(60)
        return {"type": "http.disconnect"}

    async def send(message: dict[str, object]) -> None:
        if message["type"] == "http.response.body" and message.get("body"):
            first.setdefault("at", time.monotonic() - started)
            raise anyio.get_cancelled_exc_class()

    with anyio.move_on_after(5):
        try:
            await app(scope, receive, send)  # type: ignore[arg-type]
        except BaseException:  # noqa: BLE001, S110
            pass
    assert first.get("at", 99.0) < 2.0
