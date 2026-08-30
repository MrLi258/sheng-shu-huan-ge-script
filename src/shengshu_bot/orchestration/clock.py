from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Protocol


class RuntimeClock(Protocol):
    def now(self) -> datetime: ...
    def monotonic(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...


class SystemRuntimeClock:
    def now(self) -> datetime: return datetime.now().astimezone()
    def monotonic(self) -> float: return time.monotonic()
    def sleep(self, seconds: float) -> None: time.sleep(seconds)


class FakeRuntimeClock:
    def __init__(self, now: datetime):
        self._now = now
        self._monotonic = 0.0

    def now(self) -> datetime: return self._now
    def monotonic(self) -> float: return self._monotonic
    def sleep(self, seconds: float) -> None: self.advance(seconds)
    def advance(self, seconds: float) -> None:
        seconds = max(0.0, seconds)
        self._now += timedelta(seconds=seconds)
        self._monotonic += seconds
