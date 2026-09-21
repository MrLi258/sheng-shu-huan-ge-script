from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from threading import Condition
from typing import Any

from ..runtime import PreemptionToken


class InterruptSource(StrEnum):
    POPUP = "popup"
    SCHEDULED = "scheduled"


@dataclass(frozen=True)
class InterruptRequest:
    id: str
    source: InterruptSource
    priority: int
    created_at: datetime
    deadline: datetime | None = None
    evidence: Any = None


@dataclass(order=True)
class _Queued:
    sort: tuple
    request: InterruptRequest = field(compare=False)


class RuntimeArbiter:
    def __init__(self, token: PreemptionToken):
        self.token = token
        self._condition = Condition()
        self._queue: list[_Queued] = []
        self._ids: set[tuple[InterruptSource, str]] = set()
        self._handling = False

    def submit(self, request: InterruptRequest,*,preempt:bool=True) -> bool:
        key = (request.source, request.id)
        with self._condition:
            if key in self._ids: return False
            deadline = request.deadline.timestamp() if request.deadline else float("inf")
            heapq.heappush(self._queue, _Queued((0 if request.source==InterruptSource.POPUP else 1,-request.priority,deadline,request.id,request.created_at.timestamp()),request))
            self._ids.add(key); self._condition.notify_all()
            handling = self._handling
        if preempt and not handling:self.token.request(f"{request.source.value}:{request.id}",request.priority)
        return True

    def begin_handling(self) -> None:
        with self._condition: self._handling = True

    def end_handling(self) -> None:
        with self._condition: self._handling = False

    def next_request(self) -> InterruptRequest | None:
        with self._condition:
            if not self._queue: return None
            return heapq.heappop(self._queue).request

    def complete(self, request: InterruptRequest) -> None:
        with self._condition:
            self._ids.discard((request.source, request.id))

    def complete_id(self, source: InterruptSource, request_id: str) -> None:
        with self._condition:
            self._ids.discard((source, request_id))
            self._queue = [item for item in self._queue if (item.request.source, item.request.id) != (source, request_id)]
            heapq.heapify(self._queue)

    def wait(self, timeout: float | None = None) -> None:
        with self._condition:
            if not self._queue:self._condition.wait(timeout)

    def pending(self) -> tuple[InterruptRequest, ...]:
        with self._condition: return tuple(item.request for item in sorted(self._queue))
