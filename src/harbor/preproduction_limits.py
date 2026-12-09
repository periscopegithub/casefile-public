from collections import OrderedDict
from collections.abc import Callable
from hashlib import sha256
from time import monotonic

from fastapi import HTTPException


class SubjectRateLimit:
    def __init__(self, clock: Callable[[], float] = monotonic):
        self.clock = clock
        self.windows: OrderedDict[str, tuple[float, int]] = OrderedDict()

    def check(self, origin: str, subject: str) -> None:
        key = sha256(f"{origin}\0{subject}".encode()).hexdigest()
        now = self.clock()
        start, count = self.windows.pop(key, (now, 0))
        if now - start >= 60:
            start, count = now, 0
        self.windows[key] = (start, count + 1)
        while len(self.windows) > 1024:
            self.windows.popitem(last=False)
        if count >= 180:
            raise HTTPException(429, "Too many requests; wait before trying again")


subject_rate_limit = SubjectRateLimit()
