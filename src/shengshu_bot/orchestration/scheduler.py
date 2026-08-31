from __future__ import annotations

from datetime import datetime, timedelta
from threading import Event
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
        self._stop = Event()
        self._completed_scheduled: set[tuple[str, str]] = set(); self._running_schedule = None
        self._round_seen=set()
        self._started_at=self.clock.now();self._last_boundary=self._started_at

    def stop(self): self._stop.set()

    def _active_scheduled(self, now: datetime):
        result = []
        day=self._last_boundary.date()
        while day<=now.date():
            for item in self.profile.scheduled:
                for window in item.windows:
                    deadline=datetime.combine(day,window.end,tzinfo=now.tzinfo);key=(item.id,deadline.isoformat())
                    if day.isoweekday() in window.weekdays and self._started_at<deadline<=now and key not in self._completed_scheduled:
                        self._completed_scheduled.add(key)
                        self.state.update(item.task,at=now,event='schedule-missed',message=f'{item.id}: 错过窗口，未中断当前任务')
            day+=timedelta(days=1)
        self._last_boundary=now
        for item in self.profile.scheduled:
            window = item.active_window(now)
            if window:
                deadline = window.deadline(now); key = (item.id, deadline.isoformat())
                if key not in self._completed_scheduled: result.append((item, deadline))
        return sorted(result, key=lambda value: (-value[0].priority, value[1]))

    def _run(self, task: str, deadline: datetime | None, kind: str, priority: int) -> TaskResult:
        self.state.set_current(task); self.state.update(task, at=self.clock.now(), kind=kind, priority=priority, status=RuntimeTaskStatus.RUNNING)
        result = self.run_task(task, deadline)
        if result.status in {TaskStatus.SUCCESS, TaskStatus.COMPLETED}: state = RuntimeTaskStatus.SUCCESS
        elif result.status == TaskStatus.WAITING: state = RuntimeTaskStatus.WAITING
        elif result.status == TaskStatus.PREEMPTED: state = RuntimeTaskStatus.PREEMPTED
        elif result.status in {TaskStatus.SKIPPED, TaskStatus.DRY_RUN}: state = RuntimeTaskStatus.SKIPPED
        else: state = RuntimeTaskStatus.FAILED
        next_at = self.clock.now() + timedelta(seconds=result.retry_after_seconds or self.profile.default_retry_seconds) if state in {RuntimeTaskStatus.WAITING, RuntimeTaskStatus.FAILED, RuntimeTaskStatus.SKIPPED} else None
        if state==RuntimeTaskStatus.SUCCESS and self.profile.repeat_completed and self.profile.mode=='continuous':next_at=self.clock.now()+timedelta(seconds=self.profile.default_retry_seconds)
        self.state.update(task, at=self.clock.now(), status=state, next_eligible_at=next_at, last_error="" if state == RuntimeTaskStatus.SUCCESS else result.message)
        self.state.set_current(task if state == RuntimeTaskStatus.PREEMPTED else None)
        if result.home_verified is False or result.status in {TaskStatus.CANCELLED,TaskStatus.PREEMPTED}:self._stop.set()
        return result

    def run_once(self) -> bool:
        if self._stop.is_set():return False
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
            finally: self._running_schedule = None
            if result.status != TaskStatus.PREEMPTED: self._completed_scheduled.add((definition.id, deadline.isoformat()))
            return True
        routine=sorted((item for item in self.profile.routine if item.enabled),key=lambda item:(item.order if item.order is not None else -item.priority))
        if routine and all(item.task in self._round_seen for item in routine):
            if self.profile.mode=='once':self._stop.set();return False
            self._round_seen.clear()
        for definition in routine:
            if definition.task in self._round_seen:continue
            current = self.state.get(definition.task)
            if current and current.status==RuntimeTaskStatus.SUCCESS and not self.profile.repeat_completed:continue
            if current and current.next_eligible_at and current.next_eligible_at > now: continue
            self._round_seen.add(definition.task)
            self._run(definition.task, None, "routine", definition.priority); return True
        if not routine and self.profile.mode=='once':self._stop.set()
        return False

    def run_forever(self):
        # Scheduled work is evaluated only at verified task boundaries, never by preemption.
        try:
            while not self._stop.is_set():
                if not self.run_once(): self.arbiter.wait(min(self.profile.default_retry_seconds, 1.0))
        finally:
            self._stop.set()
