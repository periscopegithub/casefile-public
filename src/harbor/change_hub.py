import asyncio
import contextlib
import logging
from collections import Counter
from dataclasses import dataclass, field

from fastapi import HTTPException
from sqlalchemy import select

from harbor.change_rows import ChangeHeadRow
from harbor.database import Database

PER_USER = 3
TOTAL = 50
POLL_SECONDS = 1.0
logger = logging.getLogger(__name__)


@dataclass
class ChangeHub:
    """Wakes open streams when the feed head moves; polls only while someone listens."""

    database: Database
    streams: Counter[str] = field(default_factory=Counter)
    listeners: int = 0
    head: tuple[int, str] | None = None
    event: asyncio.Event | None = None
    counter: int = 0
    poller: asyncio.Task[None] | None = None

    def check(self, user_id: str) -> None:
        if self.streams[user_id] >= PER_USER or sum(self.streams.values()) >= TOTAL:
            raise HTTPException(429, "Too many live connections")

    def open(self, user_id: str) -> None:
        self.streams[user_id] += 1
        self.listeners += 1
        if self.event is None:
            self.event = asyncio.Event()
        if self.poller is None or self.poller.done():
            self.poller = asyncio.create_task(self.poll())

    def close(self, user_id: str) -> None:
        self.streams[user_id] -= 1
        self.listeners -= 1
        if self.streams[user_id] <= 0:
            del self.streams[user_id]
        if self.listeners <= 0:
            self.listeners = 0
            self.head = None
            self.event = None
            self.counter = 0

    def version(self) -> int:
        return self.counter

    async def wait(self, seen: int, timeout: float) -> bool:
        if self.counter != seen:
            return True
        if self.event is None:
            self.event = asyncio.Event()
        event = self.event
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(event.wait(), max(timeout, 0))
        return self.counter != seen

    def notify(self) -> None:
        self.counter += 1
        event = self.event
        self.event = asyncio.Event()
        if event is not None:
            event.set()

    async def poll(self) -> None:
        while self.listeners:
            try:
                await self.read_heads()
            except Exception as exc:  # noqa: BLE001 -- keep waking streams after a failed read
                logger.warning("Change hub poll failed: %s", type(exc).__name__)
            await asyncio.sleep(POLL_SECONDS)

    async def read_heads(self) -> None:
        async with self.database.sessions() as session:
            rows = await session.execute(
                select(ChangeHeadRow.seq, ChangeHeadRow.epoch).where(ChangeHeadRow.id == 1)
            )
            for seq, epoch in rows.tuples():
                if self.head is not None and self.head != (seq, epoch):
                    self.notify()
                self.head = (seq, epoch)
