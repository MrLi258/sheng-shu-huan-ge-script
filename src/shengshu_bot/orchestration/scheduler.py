from __future__ import annotations

from datetime import datetime,timedelta
from threading import Event,Thread
from typing import Callable

from ..runtime import TaskResult,TaskStatus
from .arbiter import InterruptRequest,InterruptSource,RuntimeArbiter
from .clock import RuntimeClock,SystemRuntimeClock
from .config import AutomationProfile,RoutineDefinition,ScheduledDefinition,RandomDefinition
from .state import RuntimeStateStore,RuntimeTaskStatus


class Scheduler:
    def __init__(self,profile:AutomationProfile,run_task:Callable[[str,datetime|None],TaskResult],arbiter:RuntimeArbiter,state:RuntimeStateStore|None=None,clock:RuntimeClock|None=None,handle_interrupt:Callable[[InterruptRequest],bool]|None=None,complete:Callable[[RoutineDefinition|ScheduledDefinition],bool|None]|None=None,detect_random:Callable[[set[str]],RandomDefinition|None]|None=None):
        self.profile,self.run_task,self.arbiter=profile,run_task,arbiter
        self.state,self.clock=state or RuntimeStateStore(),clock or SystemRuntimeClock()
        self.handle_interrupt=handle_interrupt or (lambda _:True);self.complete=complete or (lambda _:False);self.detect_random=detect_random
        self._stop=Event();self._round_seen=set();self._sequence_pos=0;self._random_seen=set();self._post_delay_until=None;self._running_schedule=None
        self._started_at=self.clock.now();self._last_schedule_poll=self._started_at
        self._completed_scheduled:set[tuple[str,str]]=set();self._daily_completed:dict[str,object]={}

    def stop(self):self._stop.set()

    def poll_schedules(self,now:datetime|None=None):
        now=now or self.clock.now();previous=self._last_schedule_poll
        if now<previous:self._last_schedule_poll=now;return
        day=previous.date()
        while day<=now.date():
            for item in self.profile.scheduled:
                if not item.enabled:continue
                if self._daily_completed.get(item.id) and self._daily_completed[item.id]!=now.date():
                    del self._daily_completed[item.id]
                    self.state.update(item.task,at=now,event='schedule-day-reset',message=f'{item.id}: 新自然日重新等待执行',status=RuntimeTaskStatus.QUEUED,silent=False,completion_reason='',completion_source=None)
                for window in item.windows:
                    if day.isoweekday() not in window.weekdays:continue
                    start=datetime.combine(day,window.start,tzinfo=now.tzinfo);deadline=datetime.combine(day,window.end,tzinfo=now.tzinfo);key=(item.id,deadline.isoformat())
                    if key in self._completed_scheduled:continue
                    if self._started_at<start<=now<deadline:
                        request=InterruptRequest(f'{item.id}@{deadline.isoformat()}',InterruptSource.SCHEDULED,item.priority,now,deadline,(item,deadline))
                        if self.arbiter.submit(request,preempt=self._running_schedule is None):
                            self._completed_scheduled.add(key);self.state.update(item.task,at=now,event='schedule-queued',message=f'{item.id}: 已进入定时队列',kind='scheduled',priority=item.priority,schedule_id=item.id,deadline=deadline,status=RuntimeTaskStatus.QUEUED)
                    elif self._started_at<deadline<=now and start>previous:
                        self._completed_scheduled.add(key);self.state.update(item.task,at=now,event='schedule-missed',message=f'{item.id}: 触发窗口已错过')
            day+=timedelta(days=1)
        self._last_schedule_poll=now

    def _run(self,task,deadline,kind,priority):
        self.state.set_current(task);self.state.update(task,at=self.clock.now(),kind=kind,priority=priority,status=RuntimeTaskStatus.RUNNING,silent=False,last_started_at=self.clock.now(),schedule_id=self._running_schedule[0] if kind=='scheduled' else None,deadline=deadline)
        result=self.run_task(task,deadline)
        mapping={TaskStatus.COMPLETED:RuntimeTaskStatus.COMPLETED,TaskStatus.SUCCESS:RuntimeTaskStatus.SUCCESS,TaskStatus.WAITING:RuntimeTaskStatus.WAITING,TaskStatus.PREEMPTED:RuntimeTaskStatus.PREEMPTED,TaskStatus.TIMEOUT:RuntimeTaskStatus.TIMEOUT,TaskStatus.SKIPPED:RuntimeTaskStatus.SKIPPED,TaskStatus.DRY_RUN:RuntimeTaskStatus.SKIPPED}
        status=mapping.get(result.status,RuntimeTaskStatus.FAILED);delayed={RuntimeTaskStatus.WAITING,RuntimeTaskStatus.FAILED,RuntimeTaskStatus.SKIPPED}
        next_at=self.clock.now()+timedelta(seconds=result.retry_after_seconds or self.profile.default_retry_seconds) if kind=='routine' and (status in delayed or status==RuntimeTaskStatus.SUCCESS and self.profile.mode=='continuous') else None
        # A workflow's completed return only ends this visit when a configured
        # business predicate is still false; it must remain retryable next round.
        gated = bool(getattr(getattr(self, '_running_definition', None), 'complete_when', None))
        workflow_done = status == RuntimeTaskStatus.COMPLETED and not gated
        if gated and status == RuntimeTaskStatus.COMPLETED:
            status = RuntimeTaskStatus.SUCCESS
            next_at = self.clock.now() + timedelta(seconds=self.profile.default_retry_seconds) if kind == 'routine' and self.profile.mode == 'continuous' else None
        self.state.update(task,at=self.clock.now(),status=status,next_eligible_at=next_at,last_error='' if status in {RuntimeTaskStatus.SUCCESS,RuntimeTaskStatus.COMPLETED} else result.message,silent=kind in {'routine','random'} and workflow_done,completion_reason='return completed' if workflow_done else '',completion_source='workflow-return' if workflow_done else None)
        self.state.set_current(None)
        if result.home_verified is False or result.status==TaskStatus.CANCELLED:self._stop.set()
        elif result.status in {TaskStatus.FAILED,TaskStatus.TIMEOUT,TaskStatus.SKIPPED} and getattr(getattr(self,'_running_definition',None),'failure_policy','skip-round')=='stop-account':self._stop.set()
        delay=getattr(getattr(self,'_running_definition',None),'post_delay_seconds',0)
        if delay>0:
            until=self.clock.now()+timedelta(seconds=delay)
            self._post_delay_until=min(until,deadline) if deadline else until
        return result

    def _run_random(self,definition):
        self._random_seen.add(definition.task)
        self._running_definition=definition
        try:
            result=self._run(definition.task,None,'random',definition.priority)
            self._routine_silent(definition, allow_complete=result.status in {TaskStatus.SUCCESS,TaskStatus.COMPLETED,TaskStatus.ALREADY_DONE,TaskStatus.DRY_RUN})
            return result
        finally:self._running_definition=None

    def _boundary(self):
        if self._post_delay_until is not None:
            if self.clock.now()<self._post_delay_until:return None
            self._post_delay_until=None
        if self.detect_random:
            completed={item.task for item in self.profile.random if item.enabled and self._routine_silent(item)}
            found=self.detect_random(self._random_seen|completed)
            if found:
                self._run_random(found);return True
        return False

    def _routine_silent(self,definition,allow_complete=True):
        current=self.state.get(definition.task)
        if current and current.status==RuntimeTaskStatus.COMPLETED:return True
        if current and current.status==RuntimeTaskStatus.SKIPPED:allow_complete=False
        outcome=self.complete(definition) if definition.complete_when and allow_complete else False
        if outcome is True:
            self.state.update(definition.task,at=self.clock.now(),priority=getattr(definition,'priority',0),complete_when=definition.complete_when,status=RuntimeTaskStatus.COMPLETED,silent=True,completion_reason='complete_when 已满足',completion_source='condition',next_eligible_at=None,last_error='');return True
        reason='等待 static 变量初始化' if outcome is None else ''
        if current is None or current.complete_when!=definition.complete_when or current.completion_reason!=reason or current.silent:self.state.update(definition.task,at=self.clock.now(),priority=getattr(definition,'priority',0),complete_when=definition.complete_when,silent=False,completion_reason=reason)
        return False

    def _run_scheduled(self,definition,deadline):
        today=self.clock.now().date()
        current=self.state.get(definition.task)
        if current and current.status==RuntimeTaskStatus.COMPLETED:
            self.state.update(definition.task,at=self.clock.now(),event='schedule-silent',message=f'{definition.id}: 当日业务已完成',silent=True,completion_reason='当日 complete_when 已满足')
            return
        if self._daily_completed.get(definition.id)==today:
            self.state.update(definition.task,at=self.clock.now(),event='schedule-silent',message=f'{definition.id}: 当日业务已完成',silent=True,completion_reason='当日 complete_when 已满足');return
        self.state.update(definition.task,at=self.clock.now(),silent=False,completion_reason='',completion_source=None)
        self._running_schedule=(definition.id,deadline)
        self._running_definition=definition
        self.arbiter.begin_handling()
        try:result=self._run(definition.task,deadline,'scheduled',definition.priority)
        finally:self._running_schedule=None;self._running_definition=None;self.arbiter.end_handling()
        outcome=self.complete(definition) if definition.complete_when and result.status in {TaskStatus.SUCCESS,TaskStatus.COMPLETED,TaskStatus.ALREADY_DONE,TaskStatus.DRY_RUN} else False
        if (result.status==TaskStatus.COMPLETED and not definition.complete_when) or outcome is True:
            self._daily_completed[definition.id]=today;reason='return completed' if result.status==TaskStatus.COMPLETED else '当日 complete_when 已满足'
            self.state.update(definition.task,at=self.clock.now(),status=RuntimeTaskStatus.COMPLETED,silent=True,complete_when=definition.complete_when,completion_reason=reason,completion_source='workflow-return' if result.status==TaskStatus.COMPLETED else 'condition',last_error='')
        elif outcome is None:self.state.update(definition.task,at=self.clock.now(),complete_when=definition.complete_when,completion_reason='等待 static 变量初始化')

    def run_once(self):
        if self._stop.is_set():return False
        self.poll_schedules();request=self.arbiter.next_request()
        if request:
            self.arbiter.token.clear();self.arbiter.complete(request)
            if request.source==InterruptSource.POPUP:
                self.arbiter.begin_handling()
                try:
                    if not self.handle_interrupt(request):self._stop.set()
                    return True
                finally:self.arbiter.end_handling();self.arbiter.token.clear()
            definition,deadline=request.evidence
            if self.clock.now()>=deadline:self.state.update(definition.task,at=self.clock.now(),event='schedule-missed',message=f'{definition.id}: 等待期间超过结束时间',status=RuntimeTaskStatus.SKIPPED,last_error='等待期间超过结束时间',schedule_id=definition.id,deadline=deadline)
            else:self._run_scheduled(definition,deadline)
            return True
        boundary=self._boundary()
        if boundary is None:return False
        if boundary:return True
        if self.profile.round_sequence:
            expanded=[task for item in self.profile.round_sequence for _ in range(item['repeat']) for task in item['tasks']]
            definitions={item.task:item for item in self.profile.routine}
            while self._sequence_pos<len(expanded):
                task_id=expanded[self._sequence_pos];definition=definitions.get(task_id);current=self.state.get(task_id)
                if definition and definition.enabled and not (current and current.status==RuntimeTaskStatus.COMPLETED):break
                self._sequence_pos+=1
            if self._sequence_pos>=len(expanded):
                if self.profile.mode=='once':self._stop.set();return False
                self._sequence_pos=0;self._random_seen.clear();self._post_delay_until=self.clock.now()+timedelta(seconds=self.profile.default_retry_seconds);return False
            task_id=expanded[self._sequence_pos];self._sequence_pos+=1
            definition=definitions.get(task_id)
            if definition is None:return True
            self._running_definition=definition
            try:self._run(task_id,None,'routine',definition.priority)
            finally:self._running_definition=None
            self._routine_silent(definition, allow_complete=self.state.get(definition.task).status in {RuntimeTaskStatus.SUCCESS,RuntimeTaskStatus.COMPLETED});return True
        routine=sorted((item for item in self.profile.routine if item.enabled and not self._routine_silent(item)),key=lambda item:(-item.priority,item.task))
        if routine and all(item.task in self._round_seen for item in routine):
            if self.profile.mode=='once':self._stop.set();return False
            self._round_seen.clear()
        for definition in routine:
            if definition.task in self._round_seen:continue
            current=self.state.get(definition.task)
            if current and current.next_eligible_at and current.next_eligible_at>self.clock.now():continue
            self._round_seen.add(definition.task);self._running_definition=definition
            try:self._run(definition.task,None,'routine',definition.priority)
            finally:self._running_definition=None
            self._routine_silent(definition, allow_complete=self.state.get(definition.task).status in {RuntimeTaskStatus.SUCCESS,RuntimeTaskStatus.COMPLETED});return True
        if not routine and self.profile.mode=='once':self._stop.set()
        return False

    def run_forever(self):
        monitor=Thread(target=self._watch_schedules,name='scheduled-monitor',daemon=True)
        monitor.start()
        try:
            while not self._stop.is_set():
                if not self.run_once():self.arbiter.wait(min(self.profile.default_retry_seconds,1.0))
        finally:self._stop.set();monitor.join(timeout=1)

    def _watch_schedules(self):
        while not self._stop.wait(.2):
            self.poll_schedules()
