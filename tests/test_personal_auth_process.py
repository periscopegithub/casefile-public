import multiprocessing
from multiprocessing.connection import Connection
from pathlib import Path

import anyio
import httpx
import pytest
from test_personal_auth_support import Environment
from test_personal_auth_support import env as env

from harbor.personal_auth import PersonalConnection
from harbor.personal_auth_types import SCOPES, TOKEN_URL

pytestmark = pytest.mark.anyio


class ProcessStore:
    def __init__(self, path: Path):
        self.path = path

    def load(self, account: str) -> str | None:
        return self.path.read_text()

    def save(self, account: str, value: str) -> None:
        self.path.write_text(value)

    def delete(self, account: str) -> None:
        self.path.unlink(missing_ok=True)


def refresh_worker(directory: str, now: float, channel: Connection) -> None:
    path = Path(directory)

    async def run() -> None:
        def respond(request: httpx.Request) -> httpx.Response:
            assert str(request.url) == TOKEN_URL
            with (path / "refresh-count").open("a") as count:
                count.write("refresh\n")
            return httpx.Response(
                200,
                json={
                    "access_token": "new-process-access",
                    "refresh_token": "new-process-refresh",
                    "expires_in": 3600,
                    "token_type": "Bearer",
                    "scope": SCOPES,
                },
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            manager = PersonalConnection(
                path,
                "owner",
                store=ProcessStore(path / "fake-vault"),
                http=client,
                clock=lambda: now,
            )
            channel.send("ready")
            assert await anyio.to_thread.run_sync(channel.recv) == "go"
            channel.send((await manager.access_token()).get_secret_value())

    try:
        anyio.run(run)
    finally:
        channel.close()


def run_workers(path: Path, now: float) -> list[str]:
    context = multiprocessing.get_context("spawn")
    pairs = [context.Pipe() for _ in range(2)]
    workers = [
        context.Process(target=refresh_worker, args=(str(path), now, child)) for _, child in pairs
    ]
    try:
        for worker in workers:
            worker.start()
        for parent, child in pairs:
            child.close()
            assert parent.poll(15) and parent.recv() == "ready"
        for parent, _ in pairs:
            parent.send("go")
        results: list[str] = []
        for parent, _ in pairs:
            assert parent.poll(15)
            result = parent.recv()
            assert isinstance(result, str)
            results.append(result)
        for worker in workers:
            worker.join(15)
            assert worker.exitcode == 0
        return results
    finally:
        for parent, _ in pairs:
            parent.close()
        for worker in workers:
            if worker.is_alive():
                worker.terminate()
                worker.join(5)


async def test_separate_processes_serialize_rotating_refresh(env: Environment) -> None:
    await env.connect()
    (env.path / "fake-vault").write_text(next(iter(env.store.values.values())))
    results = await anyio.to_thread.run_sync(run_workers, env.path, env.now + 3601)
    assert results == ["new-process-access", "new-process-access"]
    assert (env.path / "refresh-count").read_text().splitlines() == ["refresh"]
