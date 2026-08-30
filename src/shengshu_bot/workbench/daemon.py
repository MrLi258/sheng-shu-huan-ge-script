from __future__ import annotations
import threading
from dataclasses import asdict
from ..orchestration import RuntimeArbiter,RuntimeStateStore,Scheduler,SystemRuntimeClock,TaskRunner,load_automation_config
from ..workflow import TaskDefinitionLoader
from .security import DeviceLease
from .runs import ConfirmationBroker
from .debug import RuntimeEventSink
from ..orchestration.interrupts import load_interrupts,PopupRecognizer
from ..orchestration.popup_monitor import PopupMonitor
from ..orchestration.popup_handler import PopupHandler
from ..runtime import TaskStatus,RunMode

class DaemonManager:
    def __init__(self,config,context_factory,lease=None,sink=None)->None:
        self.config=config;self.context_factory=context_factory;self._scheduler=None;self._thread=None;self._state=None;self.status="stopped";self.profile=None
        self.lease=lease or DeviceLease();self.sink=sink or RuntimeEventSink()
        self.confirmation=ConfirmationBroker(self.sink);self._context=None
        self._monitor=None;self._arbiter=None;self.mode=None;self.error=None
    def start(self,profile_id:str,mode)->None:
        if self._thread and self._thread.is_alive():raise RuntimeError("daemon 已经运行")
        automation=load_automation_config(self.config.automation_path)
        if profile_id not in automation.profiles:raise ValueError(f"未知 profile: {profile_id}")
        profile=automation.profiles[profile_id];context=self.context_factory(mode);loader=TaskDefinitionLoader();runner=TaskRunner(context);cache={}
        self._context=context;context.confirm=self.confirmation.request;context.event_sink=self.sink
        context.choose_scene=self.confirmation.choose_scene
        definitions=load_interrupts(self.config.interrupts_path)
        unknown=set(profile.enabled_interrupts)-set(definitions)
        if unknown:raise ValueError(f"弹窗白名单引用不存在的定义: {', '.join(sorted(unknown))}")
        arbiter=RuntimeArbiter(context.preemption);self._arbiter=arbiter
        recognizer=PopupRecognizer(context.vision);handler=PopupHandler(definitions,self.config.tasks_path)
        def enabled():
            current=self._state.snapshot().current_task if self._state else None
            entry=next((item for item in (*profile.routine,*profile.scheduled) if item.task==current),None)
            return profile.interrupts_for(entry) if entry else profile.enabled_interrupts
        def handle(request):
            self.sink.publish("popup-started",popup_id=request.id)
            result=handler.handle(request.id,context)
            success=result.status in {TaskStatus.SUCCESS,TaskStatus.COMPLETED,TaskStatus.DRY_RUN}
            if mode!=RunMode.DRY_RUN and success:
                success=not recognizer.detect(context.screenshot(),definitions,(request.id,))
            self.sink.publish("popup-finished",popup_id=request.id,success=success,message=result.message)
            if not success:self.error=f"弹窗 {request.id} 处理失败或仍未消失"
            return success
        def run_task(task_id,deadline):
            if task_id not in cache:cache[task_id]=loader.load(self.config.tasks_path/task_id)
            return runner.run(cache[task_id],deadline)
        previous=self._scheduler if self.status=="paused" and self.profile==profile_id else None
        self._state=self._state if previous else RuntimeStateStore()
        self._scheduler=Scheduler(profile,run_task,arbiter,self._state,SystemRuntimeClock(),handle)
        if previous:self._scheduler._completed_scheduled=set(previous._completed_scheduled)
        self.lease.acquire("daemon")
        self.profile=profile_id;self.status="running";self.mode=mode.value;self.error=None
        self._monitor=PopupMonitor(context.device,recognizer,definitions,enabled,arbiter) if definitions else None
        def work():
            try:
                if self._monitor:self._monitor.start()
                self._scheduler.run_forever()
            except Exception as exc:self.error=str(exc)
            finally:
                if self._monitor:self._monitor.stop()
                self.lease.release("daemon")
                self.status="paused" if self.status=="pausing" else "stopped"
        self._thread=threading.Thread(target=work,name="workbench-daemon",daemon=True);self._thread.start()
    def stop(self,status:str="stopped")->None:
        self.status="pausing" if status=="paused" else "stopping"
        if self._scheduler:self._scheduler.stop()
        self.confirmation.cancel()
        if self._context:self._context.preemption.request("daemon-stop",1000000)
        if self._thread:self._thread.join(timeout=3)
        if not self._thread or not self._thread.is_alive():self.status=status
    def pause(self)->None:self.stop("paused")
    def snapshot(self):
        snapshot=self._state.snapshot() if self._state else None
        return {"status":self.status,"profile":self.profile,"mode":self.mode,"error":self.error,"state":asdict(snapshot) if snapshot else None,"confirmation":self.confirmation.pending,
                "interrupts":[{"id":r.id,"source":r.source.value,"priority":r.priority} for r in self._arbiter.pending()] if self._arbiter else [],
                "events":{k:v for k,v in self.sink.snapshot()["latest"].items() if k!="screenshot"}}
