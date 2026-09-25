from __future__ import annotations
import threading
import uuid
from dataclasses import asdict,replace
from ..orchestration import RuntimeArbiter,RuntimeStateStore,Scheduler,SystemRuntimeClock,TaskRunner,load_automation_config
from ..orchestration.config import RandomDefinition
from ..workflow.executor import _template_spec
from .security import DeviceLease
from .runs import ConfirmationBroker
from .debug import RuntimeEventSink
from ..orchestration.interrupts import load_interrupts,PopupRecognizer
from ..orchestration.popup_monitor import PopupMonitor
from ..orchestration.popup_handler import NestedPopupHandler
from ..runtime import TaskStatus,TaskResult,RunMode

class DaemonManager:
    def __init__(self,config,context_factory,lease=None,sink=None,confirm=None)->None:
        self.config=config;self.context_factory=context_factory;self._scheduler=None;self._thread=None;self._state=None;self.status="stopped";self.profile=None
        self.lease=lease or DeviceLease();self.sink=sink or RuntimeEventSink()
        self.confirmation=ConfirmationBroker(self.sink);self._context=None
        self._monitor=None;self._arbiter=None;self._nested=None;self.mode=None;self.error=None
        self._confirm=confirm;self.run_id=None;self.started_at=None;self.profile_name=None;self._run_snapshot=None
    def start(self,profile_id:str,mode,inputs=None)->None:
        if self._thread and self._thread.is_alive():raise RuntimeError("daemon 已经运行")
        previous=self._scheduler if self.status=="paused" and self.profile==profile_id and self._run_snapshot else None
        context=self.context_factory(mode);runner=TaskRunner(context)
        from .scene_documents import SceneDocumentService
        from ..workflow.library import WorkflowLibrary
        from ..workflow.parameters import main_arguments
        from ..orchestration.config import validate_complete_when,resolve_profile_completions
        from ..scenes import SceneLoader,SceneRecognizer
        if previous:
            profile=self._run_snapshot['profile'];cache=self._run_snapshot['cache'];library=self._run_snapshot['library'];scenes=self._run_snapshot['scenes'];definitions=self._run_snapshot['definitions'];metrics=self._run_snapshot.get('metrics',{})
        else:
            automation=load_automation_config(self.config.automation_path)
            if profile_id not in automation.profiles:raise ValueError(f"未知 profile: {profile_id}")
            profile=automation.profiles[profile_id];cache={}
            overrides={} if inputs is None else inputs
            known={entry.task for entry in (*profile.routine,*profile.scheduled,*profile.random)}
            if not isinstance(overrides,dict) or set(overrides)-known or any(not isinstance(v,dict) for v in overrides.values()):raise ValueError('临时任务参数必须按方案中的任务 ID 映射')
            def override(entry):return replace(entry,inputs={**entry.inputs,**overrides.get(entry.task,{})})
            profile=replace(profile,routine=tuple(map(override,profile.routine)),scheduled=tuple(map(override,profile.scheduled)),random=tuple(map(override,profile.random)))
            SceneDocumentService(self.config.scenes_path,self.config.tasks_path).validate_routes()
            scenes=SceneLoader().load(self.config.scenes_path)
            library=WorkflowLibrary.from_config(self.config)
            for scene in scenes.scenes.values():
                if scene.route_task and scene.return_workflow:library.validate(scene.route_task,scene.return_workflow)
            for entry in (*profile.routine,*profile.scheduled,*profile.random):
                if hasattr(entry,'enabled') and not entry.enabled:continue
                task=library.resolve(entry.task);library.validate(task);main_arguments(task,entry.inputs)
                cache[entry.task]=task
                if hasattr(entry,'complete_when'):validate_complete_when(task,entry.complete_when)
            profile,metrics=resolve_profile_completions(profile,cache)
            definitions=load_interrupts(self.config.interrupts_path)
            unknown=set(profile.enabled_interrupts)-set(definitions)
            if unknown:raise ValueError(f"弹窗白名单引用不存在的定义: {', '.join(sorted(unknown))}")
            self._run_snapshot={'profile':profile,'cache':cache,'library':library,'scenes':scenes,'definitions':definitions,'metrics':metrics}
        runner.recovery_attempts=profile.scene_recovery_attempts
        context.scene_matcher=SceneRecognizer(context.vision,scenes,ocr_service=context.ocr_service)
        context.workflow_library=library
        self._context=context;context.confirm=self._confirm or self.confirmation.request;context.event_sink=self.sink
        if not self._confirm:context.choose_scene=self.confirmation.choose_scene
        arbiter=RuntimeArbiter(context.preemption);self._arbiter=arbiter
        if context.frame_source is None:
            from ..frame import build_frame_source
            context.frame_source=build_frame_source(
                context.device,frame_mode=self.config.frame_source,
                adb_path=self.config.adb_path,serial=self.config.serial,
                width=self.config.width,height=self.config.height,
                assets_dir=self.config.stream_assets_path,
                event_sink=getattr(context,'event_sink',None),
                allow_fallback=self.config.allow_runtime_fallback)
        from ..cli import bind_device_events
        bind_device_events(context.device, getattr(context, 'event_sink', None))
        recognizer=PopupRecognizer(context.vision); recognizer.ocr_service=context.ocr_service
        def active_entry(task_id,scheduled=False):
            schedule=self._scheduler._running_schedule if self._scheduler else None
            if schedule:return next(item for item in profile.scheduled if item.id==schedule[0])
            return next((item for item in (profile.scheduled if scheduled else (*profile.routine,*profile.random)) if item.task==task_id),None)
        def enabled():
            current=self._state.snapshot().current_task if self._state else None
            entry=active_entry(current)
            return profile.interrupts_for(entry) if entry else profile.enabled_interrupts
        self._state=self._state if previous else RuntimeStateStore()
        clock=SystemRuntimeClock();now=clock.now()
        for task in cache.values():self._state.initialize_variables(task.id,task.variables,now)
        if not previous:
            for entry in (*profile.routine,*profile.scheduled,*profile.random):
                if not entry.enabled:continue
                task=cache[entry.task]
                kind='scheduled' if hasattr(entry,'windows') else 'random' if hasattr(entry,'anchor_template') else 'routine'
                self._state.update(entry.task,at=now,task_name=task.name,kind=kind,priority=getattr(entry,'priority',0),complete_when=entry.complete_when,completion_metric=metrics.get(entry.task),condition_state='waiting' if entry.complete_when else 'not-configured',schedule_id=entry.id if hasattr(entry,'windows') else None)
        if not previous:self.run_id=uuid.uuid4().hex;self.started_at=now.isoformat()
        self.profile_name=profile.name
        def run_task(task_id,deadline):
            entry=active_entry(task_id,deadline is not None)
            task=cache[task_id]
            def changed(name,value):
                if task.variables[name].static:
                    self._state.set_variable(task_id,name,value,clock.now())
                    if entry.complete_when:complete(entry)
            context.frame['popup_stage']='workflow'
            result=runner.run(task,deadline,entry.inputs,self._state.variable_values(task_id),changed,
                recover_before=entry.ensure_home_before,recover_after=entry.ensure_home_after,
                recover_on_preempt=getattr(entry,'ensure_home_on_preempt',False),recover_on_timeout=getattr(entry,'ensure_home_on_timeout',False))
            if entry and entry.complete_when:
                complete(entry)
            if result.home_verified is False:self.error=result.message
            return result
        def complete(entry):
            from ..workflow import ExpressionEvaluator,VariableError,VariableStore
            task=cache[entry.task];definitions={name:value for name,value in task.variables.items() if value.static}
            error=''
            try:outcome=bool(ExpressionEvaluator(VariableStore(definitions,self._state.variable_values(entry.task))).evaluate(entry.complete_when));condition='met' if outcome else 'unmet'
            except VariableError:outcome=None;condition='waiting'
            except Exception as exc:outcome=False;condition='error';error=str(exc)
            current=self._state.get(entry.task)
            if current is None or current.condition_checked_at is None or (current.condition_state,current.condition_error)!=(condition,error):self._state.update(entry.task,at=clock.now(),condition_state=condition,condition_error=error,condition_checked_at=clock.now())
            return outcome
        def detect_random(seen):
            screen=context.screenshot();matches=[]
            for item in profile.random:
                if item.enabled and item.task not in seen:
                    task=cache[item.task]
                    if item.anchor_template not in task.templates:continue
                    match=context.vision.match(screen,_template_spec(task,item.anchor_template))
                    if match is not None:matches.append((item,match))
            if not matches:return None
            item,match=min(matches,key=lambda pair:(-pair[0].priority,pair[0].task))
            self._state.update(item.task,at=clock.now(),event='random-match',message=f'{item.anchor_template}: {getattr(match,"score",0):.3f}',random_match_score=float(getattr(match,'score',0)),random_triggered_at=clock.now())
            return item
        self._scheduler=Scheduler(profile,run_task,arbiter,self._state,clock,complete=complete,detect_random=detect_random)
        if not previous:
            for entry in (*profile.routine,*profile.scheduled,*profile.random):
                if entry.enabled and entry.complete_when:complete(entry)
        if previous:
            self._scheduler._completed_scheduled=set(previous._completed_scheduled)
            self._scheduler._daily_completed=dict(previous._daily_completed)
            self._scheduler._sequence_pos=previous._sequence_pos
            self._scheduler._random_seen=set(previous._random_seen)
            self._scheduler._post_delay_until=previous._post_delay_until
        active_definitions={k:v for k,v in definitions.items() if k in profile.enabled_interrupts}
        def popup_inputs(popup_id):
            entry=active_entry(self._state.snapshot().current_task if self._state else None)
            if entry and hasattr(entry,'interrupt_inputs') and popup_id in entry.interrupt_inputs:return entry.interrupt_inputs[popup_id]
            return profile.interrupt_inputs.get(popup_id,{})
        nested=NestedPopupHandler(active_definitions,library,recognizer,enabled,inputs=popup_inputs,chain_timeout_seconds=profile.chain_timeout_seconds,arbiter=arbiter);self._nested=nested
        nested.context=context
        self._scheduler.handle_interrupt=lambda request:nested.handle_request(context,request)
        context.interrupt_arbiter=arbiter
        context.interrupt_drain=lambda:nested.drain(context)
        self.lease.acquire("daemon")
        self.profile=profile_id;self.status="running";self.mode=mode.value;self.error=None
        context.interrupt_checkpoint=nested.checkpoint
        context.interrupt_action_gate=nested.action_gate
        context.interrupt_push_scoped=lambda defs:nested.push_scoped(defs)
        context.interrupt_pop_scoped=lambda ids:nested.pop_scoped(ids)
        self._monitor=PopupMonitor(context.device,recognizer,active_definitions,nested.active_enabled,arbiter=arbiter,observe=nested.observe,on_error=nested.monitor_failed,frame_source=context.frame_source,sustain_provider=nested.sustain_ids,event_sink=getattr(context,'event_sink',None)) if active_definitions else None
        def definitions_applied(value):
            if self._monitor:self._monitor.definitions=value
            if self._run_snapshot:self._run_snapshot['definitions']=value
        nested.on_definitions_applied=definitions_applied
        def work():
            try:
                if self._monitor:self._monitor.start()
                nested.drain(context)
                self._scheduler.run_forever()
            except Exception as exc:self.error=str(exc)
            finally:
                if self._monitor:self._monitor.stop()
                frame_source=getattr(context,'frame_source',None)
                if frame_source is not None and hasattr(frame_source,'close'):
                    try:frame_source.close()
                    except Exception:pass
                context.frame_source=None
                self.lease.release("daemon")
                self.status="paused" if self.status=="pausing" else "stopped"
        self._thread=threading.Thread(target=work,name="workbench-daemon",daemon=True);self._thread.start()

    def refresh_interrupts(self):
        if not self._nested or not self.profile:return
        definitions=load_interrupts(self.config.interrupts_path)
        enabled=load_automation_config(self.config.automation_path).profiles[self.profile].enabled_interrupts
        # 素材可能被重新采集，模板缓存按 mtime 失效；这里全清确保新锚点探针/图像立即生效
        if self._context:self._context.vision.invalidate_template_cache()
        self._nested.stage_definitions({key:definitions[key] for key in enabled if key in definitions})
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
        expanded=[task for item in self._scheduler.profile.round_sequence for _ in range(item['repeat']) for task in item['tasks']] if self._scheduler else []
        position=self._scheduler._sequence_pos if self._scheduler else 0
        return {"status":self.status,"profile":self.profile,"profile_name":self.profile_name,"run_id":self.run_id,"started_at":self.started_at,"mode":self.mode,"error":self.error,"state":asdict(snapshot) if snapshot else None,"confirmation":self.confirmation.pending,
                "round":{"position":position,"total":len(expanded),"next":expanded[position] if position<len(expanded) else None,"random_seen":sorted(self._scheduler._random_seen),"post_delay_until":self._scheduler._post_delay_until.isoformat() if self._scheduler._post_delay_until else None} if self._scheduler else None,
                "interrupts":[{"id":r.id,"source":r.source.value,"priority":r.priority} for r in self._arbiter.pending()] if self._arbiter else [],
                "events":{k:v for k,v in self.sink.snapshot()["latest"].items() if k!="screenshot"}}
