from __future__ import annotations

from datetime import datetime, timedelta
from threading import Event, Thread
from typing import Callable

from ..runtime import TaskResult, TaskStatus
from .arbiter import InterruptRequest, InterruptSource, RuntimeArbiter
from .clock import RuntimeClock, SystemRuntimeClock
from .config import AutomationProfile, ScheduledDefinition
from .state import RuntimeStateStore, RuntimeTaskStatus


class Scheduler:
    def __init__(self, profile: AutomationProfile, run_task: Callable[[str, datetime | None], TaskResult], arbiter: RuntimeArbiter, state: RuntimeStateStore | None = None, clock: RuntimeClock | None = None, handle_interrupt: Callable[[InterruptRequest], bool] | None = None):
        self.profile, self.run_task, self.arbiter = profile, run_task, arbiter
        self.state, self.clock = state or RuntimeStateStore(), clock or SystemRuntimeClock()
        self.handle_interrupt = handle_interrupt or (lambda _: True)
        self._stop = Event(); self._watcher: Thread | None = None
        self._completed_scheduled: set[tuple[str, str]] = set(); self._running_schedule = None

    def stop(self): self._stop.set()

    def _active_scheduled(self, now: datetime):
        result = []
        for item in self.profile.scheduled:
            window = item.active_window(now)
            if window:
                deadline = window.deadline(now); key = (item.id, deadline.isoformat())
                if key not in self._completed_scheduled: result.append((item, deadline))
        return sorted(result, key=lambda value: (-value[0].priority, value[1]))

    def _watch(self):
        while not self._stop.is_set():
            now = self.clock.now()
            if self._running_schedule and now >= self._running_schedule[1]: self.arbiter.token.request("schedule-window-expired", 10_000)
            else:
                active = self._active_scheduled(now)
                if active:
                    item, deadline = active[0]
                    if not self._running_schedule or item.id!=self._running_schedule[0]:
                        self.arbiter.submit(InterruptRequest(item.id, InterruptSource.SCHEDULED, item.priority, now, deadline))
            self._stop.wait(.25)

    def _run(self, task: str, deadline: datetime | None, kind: str, priority: int) -> TaskResult:
        self.state.set_current(task); self.state.update(task, at=self.clock.now(), kind=kind, priority=priority, status=RuntimeTaskStatus.RUNNING)
        result = self.run_task(task, deadline)
        if result.status in {TaskStatus.SUCCESS, TaskStatus.COMPLETED}: state = RuntimeTaskStatus.SUCCESS
        elif result.status == TaskStatus.WAITING: state = RuntimeTaskStatus.WAITING
        elif result.status == TaskStatus.PREEMPTED: state = RuntimeTaskStatus.PREEMPTED
        elif result.status in {TaskStatus.SKIPPED, TaskStatus.DRY_RUN}: state = RuntimeTaskStatus.SKIPPED
        else: state = RuntimeTaskStatus.FAILED
        next_at = self.clock.now() + timedelta(seconds=result.retry_after_seconds or self.profile.default_retry_seconds) if state in {RuntimeTaskStatus.WAITING, RuntimeTaskStatus.FAILED, RuntimeTaskStatus.SKIPPED} else None
        self.state.update(task, at=self.clock.now(), status=state, next_eligible_at=next_at, last_error="" if state == RuntimeTaskStatus.SUCCESS else result.message)
        self.state.set_current(task if state == RuntimeTaskStatus.PREEMPTED else None)
        return result

    def run_once(self) -> bool:
        now = self.clock.now(); request = self.arbiter.next_request()
        if request:
            self.arbiter.token.clear()
            if request.source == InterruptSource.POPUP:
                self.arbiter.begin_handling()
                try:
                    if not self.handle_interrupt(request): self._stop.set()
                    return True
                finally:
                    self.arbiter.complete(request); self.arbiter.end_handling(); self.arbiter.token.clear()
            self.arbiter.complete(request)
        active = self._active_scheduled(now)
        if active:
            definition, deadline = active[0]; self._running_schedule = (definition.id, deadline)
            try: result = self._run(definition.task, deadline, "scheduled", definition.priority)
            finally: self._running_schedule = None; self.arbiter.token.clear()
            if result.status != TaskStatus.PREEMPTED: self._completed_scheduled.add((definition.id, deadline.isoformat()))
            return True
        for definition in sorted(self.profile.routine, key=lambda item: -item.priority):
            current = self.state.get(definition.task)
            if current and current.status == RuntimeTaskStatus.SUCCESS: continue
            if current and current.next_eligible_at and current.next_eligible_at > now: continue
            self._run(definition.task, None, "routine", definition.priority); return True
        return False

    def run_forever(self):
        self._watcher = Thread(target=self._watch, daemon=True); self._watcher.start()
        try:
            while not self._stop.is_set():
                if not self.run_once(): self.arbiter.wait(min(self.profile.default_retry_seconds, 1.0))
        finally:
            self._stop.set()
            if self._watcher: self._watcher.join(timeout=2)
