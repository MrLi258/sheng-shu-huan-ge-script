from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from threading import RLock
from typing import Callable


class RuntimeTaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"
    PREEMPTED = "preempted"


@dataclass(frozen=True)
class TaskProgress:
    target: int | None = None
    completed: int | None = None
    remaining: int | None = None
    iterations: int = 0
    stalled_iterations: int = 0

    def __post_init__(self) -> None:
        numeric = (self.target, self.completed, self.remaining, self.iterations, self.stalled_iterations)
        if any(value is not None and value < 0 for value in numeric): raise ValueError("任务进度不得为负数")
        if self.target is not None and self.remaining is not None and self.remaining > self.target: raise ValueError("remaining 不得大于 target")
        if self.target is not None and self.completed is not None and self.remaining is not None and self.completed != self.target - self.remaining:
            raise ValueError("completed 必须等于 target - remaining")


@dataclass(frozen=True)
class RuntimeTaskState:
    task_id: str
    kind: str = "routine"
    priority: int = 0
    status: RuntimeTaskStatus = RuntimeTaskStatus.QUEUED
    progress: TaskProgress = TaskProgress()
    next_eligible_at: datetime | None = None
    last_ocr_text: str = ""
    last_error: str = ""


@dataclass(frozen=True)
class RuntimeEvent:
    sequence: int
    kind: str
    task_id: str | None
    at: datetime
    message: str = ""


@dataclass(frozen=True)
class RuntimeStateSnapshot:
    current_task: str | None
    tasks: tuple[RuntimeTaskState, ...]
    events: tuple[RuntimeEvent, ...]


class RuntimeStateStore:
    def __init__(self) -> None:
        self._lock = RLock()
        self._current: str | None = None
        self._tasks: dict[str, RuntimeTaskState] = {}
        self._events: list[RuntimeEvent] = []
        self._subscribers: list[Callable[[RuntimeEvent], None]] = []
        self._sequence = 0

    def update(self, task_id: str, *, at: datetime, event: str = "state", message: str = "", **changes) -> RuntimeTaskState:
        with self._lock:
            state = replace(self._tasks.get(task_id, RuntimeTaskState(task_id)), **changes)
            self._tasks[task_id] = state
            self._sequence += 1
            item = RuntimeEvent(self._sequence, event, task_id, at, message)
            self._events.append(item)
            self._events=self._events[-2000:]
            subscribers = tuple(self._subscribers)
        for callback in subscribers: callback(item)
        return state

    def set_current(self, task_id: str | None) -> None:
        with self._lock: self._current = task_id

    def get(self, task_id: str) -> RuntimeTaskState | None:
        with self._lock: return self._tasks.get(task_id)

    def snapshot(self) -> RuntimeStateSnapshot:
        with self._lock:
            return RuntimeStateSnapshot(self._current, tuple(self._tasks.values()), tuple(self._events))

    def subscribe(self, callback: Callable[[RuntimeEvent], None]) -> Callable[[], None]:
        with self._lock: self._subscribers.append(callback)
        def unsubscribe() -> None:
            with self._lock:
                if callback in self._subscribers: self._subscribers.remove(callback)
        return unsubscribe
