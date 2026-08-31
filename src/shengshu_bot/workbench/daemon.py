from __future__ import annotations
import threading
from dataclasses import asdict,replace
from ..orchestration import RuntimeArbiter,RuntimeStateStore,Scheduler,SystemRuntimeClock,TaskRunner,load_automation_config
from .security import DeviceLease
from .runs import ConfirmationBroker
from .debug import RuntimeEventSink
from ..orchestration.interrupts import load_interrupts,PopupRecognizer
from ..orchestration.popup_monitor import PopupMonitor
from ..orchestration.popup_handler import NestedPopupHandler
from ..runtime import TaskStatus,RunMode

class DaemonManager:
    def __init__(self,config,context_factory,lease=None,sink=None,confirm=None)->None:
        self.config=config;self.context_factory=context_factory;self._scheduler=None;self._thread=None;self._state=None;self.status="stopped";self.profile=None
        self.lease=lease or DeviceLease();self.sink=sink or RuntimeEventSink()
        self.confirmation=ConfirmationBroker(self.sink);self._context=None
        self._monitor=None;self._arbiter=None;self.mode=None;self.error=None
        self._confirm=confirm
    def start(self,profile_id:str,mode,inputs=None)->None:
        if self._thread and self._thread.is_alive():raise RuntimeError("daemon 已经运行")
        automation=load_automation_config(self.config.automation_path)
        if profile_id not in automation.profiles:raise ValueError(f"未知 profile: {profile_id}")
        profile=automation.profiles[profile_id];context=self.context_factory(mode);runner=TaskRunner(context);cache={}
        overrides={} if inputs is None else inputs
        known={entry.task for entry in (*profile.routine,*profile.scheduled)}
        if not isinstance(overrides,dict) or set(overrides)-known or any(not isinstance(v,dict) for v in overrides.values()):raise ValueError('临时任务参数必须按方案中的任务 ID 映射')
        def override(entry):return replace(entry,inputs={**entry.inputs,**overrides.get(entry.task,{})})
        profile=replace(profile,routine=tuple(map(override,profile.routine)),scheduled=tuple(map(override,profile.scheduled)))
        from .scene_documents import SceneDocumentService
        from ..workflow.library import WorkflowLibrary
        from ..workflow.parameters import main_arguments
        from ..scenes import SceneLoader,SceneRecognizer
        SceneDocumentService(self.config.scenes_path,self.config.tasks_path).validate_routes()
        scenes=SceneLoader().load(self.config.scenes_path)
        context.scene_matcher=SceneRecognizer(context.vision,scenes)
        library=WorkflowLibrary(self.config.tasks_path)
        for scene in scenes.scenes.values():
            if scene.route_task and scene.return_workflow:library.validate(scene.route_task,scene.return_workflow)
        for entry in (*profile.routine,*profile.scheduled):
            if hasattr(entry,'enabled') and not entry.enabled:continue
            task=library.resolve(entry.task);library.validate(task);main_arguments(task,entry.inputs)
            cache[entry.task]=task
        context.workflow_library=library
        self._context=context;context.confirm=self._confirm or self.confirmation.request;context.event_sink=self.sink
        if not self._confirm:context.choose_scene=self.confirmation.choose_scene
        definitions=load_interrupts(self.config.interrupts_path)
        unknown=set(profile.enabled_interrupts)-set(definitions)
        if unknown:raise ValueError(f"弹窗白名单引用不存在的定义: {', '.join(sorted(unknown))}")
        arbiter=RuntimeArbiter(context.preemption);self._arbiter=arbiter
        recognizer=PopupRecognizer(context.vision)
        def active_entry(task_id,scheduled=False):
            schedule=self._scheduler._running_schedule if self._scheduler else None
            if schedule:return next(item for item in profile.scheduled if item.id==schedule[0])
            return next((item for item in (profile.scheduled if scheduled else profile.routine) if item.task==task_id),None)
        def enabled():
            current=self._state.snapshot().current_task if self._state else None
            entry=active_entry(current)
            return profile.interrupts_for(entry) if entry else profile.enabled_interrupts
        def run_task(task_id,deadline):
            entry=active_entry(task_id,deadline is not None)
            result=runner.run(cache[task_id],deadline,entry.inputs)
            if result.home_verified is False:self.error=result.message
            return result
        previous=self._scheduler if self.status=="paused" and self.profile==profile_id else None
        self._state=self._state if previous else RuntimeStateStore()
        self._scheduler=Scheduler(profile,run_task,arbiter,self._state,SystemRuntimeClock())
        if previous:self._scheduler._completed_scheduled=set(previous._completed_scheduled)
        nested=NestedPopupHandler({k:v for k,v in definitions.items() if k in profile.enabled_interrupts},library,recognizer,enabled)
        self.lease.acquire("daemon")
        self.profile=profile_id;self.status="running";self.mode=mode.value;self.error=None
        context.interrupt_checkpoint=nested.checkpoint
        self._monitor=PopupMonitor(context.device,recognizer,definitions,enabled,observe=nested.observe,on_error=lambda error:setattr(nested,'error',error)) if definitions else None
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
