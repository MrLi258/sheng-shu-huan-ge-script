from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from threading import RLock
from typing import Callable
from typing import Any

from ..workflow.values import VariableDefinition,VariableStore


class RuntimeTaskStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    SUCCESS = "success"
    FAILED = "failed"
    SKIPPED = "skipped"
    PREEMPTED = "preempted"
    TIMEOUT = "timeout"
    COMPLETED = "completed"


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
    task_name: str = ""
    kind: str = "routine"
    priority: int = 0
    status: RuntimeTaskStatus = RuntimeTaskStatus.QUEUED
    progress: TaskProgress = TaskProgress()
    next_eligible_at: datetime | None = None
    last_ocr_text: str = ""
    last_error: str = ""
    complete_when: str | None = None
    silent: bool = False
    completion_reason: str = ""
    schedule_id: str | None = None
    deadline: datetime | None = None
    last_started_at: datetime | None = None
    updated_at: datetime | None = None
    condition_state: str = "not-configured"
    condition_checked_at: datetime | None = None
    condition_error: str = ""
    completion_source: str | None = None
    random_match_score: float | None = None
    random_triggered_at: datetime | None = None
    completion_metric: dict[str, Any] | None = None


@dataclass(frozen=True)
class RuntimeVariableState:
    task_id: str
    name: str
    type: str
    initialized: bool
    value: Any = None
    updated_at: datetime | None = None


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
    variables: tuple[RuntimeVariableState, ...]
    events: tuple[RuntimeEvent, ...]


class RuntimeStateStore:
    def __init__(self) -> None:
        self._lock = RLock()
        self._current: str | None = None
        self._tasks: dict[str, RuntimeTaskState] = {}
        self._variables: dict[tuple[str,str],RuntimeVariableState] = {}
        self._events: list[RuntimeEvent] = []
        self._subscribers: list[Callable[[RuntimeEvent], None]] = []
        self._sequence = 0

    def update(self, task_id: str, *, at: datetime, event: str = "state", message: str = "", **changes) -> RuntimeTaskState:
        with self._lock:
            state = replace(self._tasks.get(task_id, RuntimeTaskState(task_id)), updated_at=at, **changes)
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
            return RuntimeStateSnapshot(self._current,tuple(self._tasks.values()),tuple(self._variables[key] for key in sorted(self._variables)),tuple(self._events))

    def initialize_variables(self,task_id:str,definitions:dict[str,VariableDefinition],at:datetime)->None:
        current={name:definition for name,definition in definitions.items() if definition.static}
        with self._lock:
            for key in [key for key in self._variables if key[0]==task_id and key[1] not in current]:del self._variables[key]
            for name,definition in current.items():
                key=(task_id,name);old=self._variables.get(key)
                if old and old.type==definition.type.value and (not old.initialized or VariableStore._valid(old.value,definition.type)):continue
                self._variables[key]=RuntimeVariableState(task_id,name,definition.type.value,definition.has_default,definition.default if definition.has_default else None,at if definition.has_default else None)

    def variable_values(self,task_id:str)->dict[str,Any]:
        with self._lock:return {name:item.value for (owner,name),item in self._variables.items() if owner==task_id and item.initialized}

    def set_variable(self,task_id:str,name:str,value:Any,at:datetime)->None:
        with self._lock:
            key=(task_id,name);item=self._variables.get(key)
            if item is None:raise ValueError(f'static 变量未声明: {task_id}.{name}')
            self._variables[key]=replace(item,initialized=True,value=value,updated_at=at)
            self._sequence+=1;event=RuntimeEvent(self._sequence,'variable-updated',task_id,at)
            self._events.append(event);self._events=self._events[-2000:];subscribers=tuple(self._subscribers)
        for callback in subscribers:callback(event)

    def subscribe(self, callback: Callable[[RuntimeEvent], None]) -> Callable[[], None]:
        with self._lock: self._subscribers.append(callback)
        def unsubscribe() -> None:
            with self._lock:
                if callback in self._subscribers: self._subscribers.remove(callback)
        return unsubscribe
