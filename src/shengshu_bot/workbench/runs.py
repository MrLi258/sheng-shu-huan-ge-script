from __future__ import annotations
import threading, time, uuid
from dataclasses import dataclass, field, replace
from typing import Any
from ..runtime import RunMode, TaskStatus
from ..workflow import TaskDefinitionLoader, WorkflowExecutor
from .debug import DebugController, RuntimeEventSink
from .security import DeviceLease

def _with_popup_handler(context,library,definitions,enabled,run,inputs=None,active=None,chain_timeout_seconds=180.0,scoped=None):
    enabled=tuple(enabled or ())
    unknown=set(enabled)-set(definitions)
    if unknown:raise ValueError('未知弹窗白名单: '+', '.join(sorted(unknown)))
    if not enabled:return run()
    from ..orchestration.interrupts import PopupRecognizer
    from ..orchestration.popup_handler import NestedPopupHandler
    from ..orchestration.popup_monitor import PopupMonitor
    from ..orchestration.arbiter import RuntimeArbiter
    from ..runtime import PreemptionToken
    selected={key:definitions[key] for key in enabled};recognizer=PopupRecognizer(context.vision);recognizer.ocr_service=getattr(context,'ocr_service',None)
    allowed=lambda:tuple(active()) if active else enabled
    arbiter=RuntimeArbiter(getattr(context,'preemption',None) or PreemptionToken())
    if getattr(context,'frame_source',None) is None:
        from ..frame import OnDemandFrameSource
        context.frame_source=OnDemandFrameSource(context.device)
    nested=NestedPopupHandler(selected,library,recognizer,allowed,inputs=inputs,chain_timeout_seconds=chain_timeout_seconds,arbiter=arbiter)
    nested.context=context
    previous=getattr(context,'interrupt_checkpoint',None);context.interrupt_checkpoint=nested.checkpoint
    previous_gate=getattr(context,'interrupt_action_gate',None);context.interrupt_action_gate=nested.action_gate
    previous_drain=getattr(context,'interrupt_drain',None);previous_arbiter=getattr(context,'interrupt_arbiter',None)
    context.interrupt_drain=lambda:nested.drain(context);context.interrupt_arbiter=arbiter
    previous_push=getattr(context,'interrupt_push_scoped',None);previous_pop=getattr(context,'interrupt_pop_scoped',None)
    context.interrupt_push_scoped=nested.push_scoped;context.interrupt_pop_scoped=nested.pop_scoped
    monitor=PopupMonitor(context.device,recognizer,selected,nested.active_enabled,arbiter=arbiter,observe=nested.observe,on_error=nested.monitor_failed,frame_source=context.frame_source,sustain_provider=nested.sustain_ids,event_sink=getattr(context,'event_sink',None))
    nested.on_definitions_applied=lambda value:setattr(monitor,'definitions',value)
    scoped_ids=list(scoped or ())
    try:
        monitor.start()
        if scoped:nested.push_scoped(scoped)
        nested.drain(context)
        result=run()
        if not getattr(context,'automation_blocked',False):nested.drain(context)
        return result
    finally:
        if scoped_ids:nested.pop_scoped(scoped_ids)
        monitor.stop();context.interrupt_checkpoint=previous;context.interrupt_drain=previous_drain;context.interrupt_arbiter=previous_arbiter;context.interrupt_action_gate=previous_gate;context.interrupt_push_scoped=previous_push;context.interrupt_pop_scoped=previous_pop

def _run_lifecycle_workflow(context,library,task,workflow,inputs,definitions,enabled):
    return _with_popup_handler(context,library,definitions,enabled,lambda:WorkflowExecutor().run(task,context,workflow,function_inputs=inputs),scoped=getattr(task,'expected_popups',None) or None)

def _run_account_plan(context,library,popup_definitions,plan,rounds,on_progress=None,runtime_state=None,daily_store=None,account_id=None):
    """Run a frozen account plan for a finite number of rounds."""
    from ..orchestration import RuntimeArbiter, RuntimeStateStore, Scheduler, SystemRuntimeClock, TaskRunner
    from ..orchestration.account_scheduler import PlanResult
    from ..orchestration.daily_state import checkpoint_from_state, condition_fingerprint
    from ..orchestration.config import enabled_entries, enabled_profile_data, parse_automation_config, resolve_profile_completions
    profile_id=str(plan["id"]);profile_raw=enabled_profile_data(plan.get("profile") or {})
    profile=parse_automation_config({"schema_version":2,"profiles":{profile_id:profile_raw}}).profiles[profile_id]
    state=runtime_state or RuntimeStateStore();clock=SystemRuntimeClock();runner=TaskRunner(context,recovery_attempts=profile.scene_recovery_attempts);entries=enabled_entries(profile)
    cache={entry.task:library.resolve(entry.task) for entry in entries}
    profile, metrics = resolve_profile_completions(profile, cache)
    entries=enabled_entries(profile)
    now=clock.now()
    for task in cache.values():state.initialize_variables(task.id,task.variables,now)
    fingerprints={};active_keys=set()
    if daily_store is not None and account_id is not None:
        for entry in entries:
            if not entry.complete_when:continue
            task=cache[entry.task]; fingerprint=condition_fingerprint(account_id,profile_id,task,entry,entry.complete_when,metrics.get(entry.task)); fingerprints[entry.task]=fingerprint
            key=daily_store.key(account_id,profile_id,entry.task);active_keys.add(key);saved=daily_store.get(key,fingerprint)
            if saved:
                for name,value in (saved.get('variables') or {}).items():
                    try:state.set_variable(entry.task,name,value,now)
                    except (KeyError,ValueError,TypeError):pass
                if saved.get('completed'):
                    from ..orchestration.state import RuntimeTaskStatus
                    state.update(entry.task,at=now,status=RuntimeTaskStatus.COMPLETED,complete_when=entry.complete_when,condition_state=saved.get('condition_state','met'),completion_source=saved.get('completion_source') or 'condition',silent=True,completion_reason='当日 complete_when 已满足')
        daily_store.prune_accounts({str(account_id)},active_keys)
    for entry in entries:
        task=cache[entry.task];kind="scheduled" if hasattr(entry,"windows") else "random" if hasattr(entry,"anchor_template") else "routine"
        changes=dict(task_name=task.name,kind=kind,priority=getattr(entry,"priority",0),complete_when=entry.complete_when,completion_metric=metrics.get(entry.task))
        if state.get(entry.task) is None:
            changes['condition_state']='waiting' if entry.complete_when else 'not-configured'
        state.update(entry.task,at=now,**changes)
    terminal_failure=None;last_round_failed=False;retry_next_round=set()
    def run_task(task_id,deadline):
        nonlocal terminal_failure,last_round_failed
        entry=next(item for item in entries if item.task==task_id)
        def changed(name,value):
            if cache[task_id].variables[name].static:
                state.set_variable(task_id,name,value,clock.now())
                if entry.complete_when:complete(entry)
        result=runner.run(cache[task_id],deadline,entry.inputs,state.variable_values(task_id),changed,
            recover_before=entry.ensure_home_before,recover_after=entry.ensure_home_after,
            recover_on_preempt=getattr(entry,"ensure_home_on_preempt",True),
            recover_on_timeout=getattr(entry,"ensure_home_on_timeout",True))
        if result.status in {TaskStatus.FAILED,TaskStatus.TIMEOUT,TaskStatus.SKIPPED}:
            last_round_failed=True
            if result.home_verified is False or entry.failure_policy=='stop-account':terminal_failure=result
            else:retry_next_round.add(task_id)
        elif result.status==TaskStatus.CANCELLED or result.home_verified is False:terminal_failure=result
        return result
    def complete(entry):
        from ..workflow import ExpressionEvaluator, VariableStore
        task=cache[entry.task];definitions={name:value for name,value in task.variables.items() if value.static}
        error=''
        try:outcome=bool(ExpressionEvaluator(VariableStore(definitions,state.variable_values(entry.task))).evaluate(entry.complete_when));condition='met' if outcome else 'unmet'
        except Exception as exc:outcome=None;condition='waiting' if '未初始化' in str(exc) else 'error';error='' if condition=='waiting' else str(exc)
        state.update(entry.task,at=clock.now(),condition_state=condition,condition_error=error,condition_checked_at=clock.now())
        return outcome
    def persist():
        if daily_store is None or account_id is None:return
        for entry in entries:
            if entry.complete_when:
                daily_store.put(daily_store.key(account_id,profile_id,entry.task),checkpoint_from_state(state,entry,fingerprints[entry.task]))
    def active_entry():
        current=state.snapshot().current_task
        return next((item for item in entries if item.task==current),None)
    def run_rounds():
        nonlocal last_round_failed
        for round_number in range(1,rounds+1):
            last_round_failed=False;retry_next_round.clear()
            scheduler_arbiter=getattr(context,'interrupt_arbiter',None) or RuntimeArbiter(context.preemption)
            def handle_popup(_request):
                if context.interrupt_drain:context.interrupt_drain()
                return not context.automation_blocked
            scheduler=Scheduler(replace(profile,mode="once"),run_task,scheduler_arbiter,state,clock,complete=complete,handle_interrupt=handle_popup)
            scheduler.run_forever()
            persist()
            if on_progress:on_progress(round_number,state.snapshot())
            if terminal_failure:break
            for task_id in retry_next_round:state.update(task_id,at=clock.now(),next_eligible_at=None,silent=False,completion_source=None)
    def changed(_event):
        persist()
        if on_progress:on_progress(0,state.snapshot())
    unsubscribe=state.subscribe(changed)
    try:_with_popup_handler(context,library,popup_definitions,profile.enabled_interrupts,run_rounds,
        lambda popup_id:getattr(active_entry(),'interrupt_inputs',{}).get(popup_id,profile.interrupt_inputs.get(popup_id,{})),
        lambda:profile.interrupts_for(active_entry()) if active_entry() else profile.enabled_interrupts, chain_timeout_seconds=profile.chain_timeout_seconds)
    finally:
        if unsubscribe:unsubscribe()
    snapshot=state.snapshot();tasks=[vars(item) for item in snapshot.tasks]
    completion_done=all(not item.complete_when or item.completion_source for item in snapshot.tasks)
    return PlanResult(terminal_failure is None,completion_done,tasks,terminal_failure.message if terminal_failure else "",[vars(item) for item in snapshot.variables],snapshot.current_task)

def _redact(value, secrets):
    if isinstance(value,dict):
        return {str(k):("[REDACTED]" if any(word in str(k).lower() for word in ("password","secret","credential","token")) else _redact(v,secrets)) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [_redact(v,secrets) for v in value]
    if isinstance(value,str):
        for secret in secrets:
            if isinstance(secret,str) and secret:value=value.replace(secret,"[REDACTED]")
        return value
    return "[REDACTED]" if value is not None and any(value == secret for secret in secrets) else value

class _RedactingSink:
    def __init__(self, sink, secrets, defaults=None): self._sink, self._secrets, self._defaults = sink, secrets, defaults or {}
    def publish(self, event_type, **payload): return self._sink.publish(event_type, **_redact({**self._defaults,**payload}, self._secrets))
    def __getattr__(self, name): return getattr(self._sink, name)

class _FanoutSink:
    def __init__(self,*sinks):self._sinks=sinks
    def publish(self,event_type,**payload):
        result=None
        for sink in self._sinks:
            published=sink.publish(event_type,**payload)
            if result is None:result=published
        return result

class ConfirmationBroker:
    def __init__(self,sink:RuntimeEventSink,timeout:float=120)->None:
        self.sink=sink;self.timeout=timeout;self._condition=threading.Condition();self._pending=None;self._answer=None
    @property
    def pending(self):return self._pending
    def request(self,prompt:str)->bool:
        return bool(self._request(prompt))
    def choose_scene(self,choices:list[dict])->int|None:
        result=self._request("场景有多个候选，请选择返回路线",choices)
        return result if type(result) is int else None
    def _request(self,prompt:str,choices=None):
        with self._condition:
            self._pending={"id":uuid.uuid4().hex,"prompt":prompt};self._answer=None
            if choices:self._pending["choices"]=choices
            self.sink.publish("confirmation-required",**self._pending)
            deadline=time.monotonic()+self.timeout
            while self._answer is None and time.monotonic()<deadline:
                self._condition.wait(min(.5,max(0,deadline-time.monotonic())))
            answer=self._answer;self._pending=None;self._answer=None
            return answer
    def answer(self,confirmation_id:str,accepted:bool,choice:int|None=None)->None:
        with self._condition:
            if not self._pending or self._pending["id"]!=confirmation_id:raise ValueError("确认请求已失效")
            if self._pending.get("choices") and accepted:
                if type(choice) is not int or not 0<=choice<len(self._pending["choices"]):raise ValueError("场景选择索引无效")
                self._answer=choice
            else:self._answer=accepted
            self._condition.notify_all()
    def cancel(self)->None:
        with self._condition:self._answer=False;self._condition.notify_all()

@dataclass
class RunSession:
    id:str
    task_id:str
    mode:str
    status:str="created"
    result:Any=None
    controller:DebugController|None=None
    confirmation:ConfirmationBroker|None=None
    thread:threading.Thread|None=None
    context:Any=None
    documents:dict=field(default_factory=dict)
    snapshot:dict|None=None
    sink:Any=None
    sensitive_values:set[str]=field(default_factory=set)
    current_node_id:str|None=None
    current_route:str|None=None
    lifecycle_trace:list[dict]=field(default_factory=list)
    account_ids:list[str]=field(default_factory=list)
    current_account_id:str|None=None
    account_runs:list[dict]=field(default_factory=list)
    include_plan:bool=False
    plan_rounds:int=1
    account_failure_policy:str="stop-all"
    lifecycle_breakpoints:set[str]=field(default_factory=set)
    account_debug_sinks:dict[str,Any]=field(default_factory=dict)
    created_at:float=field(default_factory=time.time)

class RunManager:
    def __init__(self,tasks_root,context_factory,lease=None,config=None)->None:
        self.tasks_root=tasks_root;self.context_factory=context_factory;self.sink=RuntimeEventSink()
        self._lock=threading.RLock();self._active=None;self.sessions={}
        self.lease=lease or DeviceLease()
        self.config=config
    def _register_popup_documents(self,library,definitions,popup_ids):
        if not popup_ids or self.config is None:return
        from .popup_documents import PopupDocumentService
        documents=PopupDocumentService(self.config.interrupts_path,self.tasks_root)
        for popup_id in popup_ids:
            document=documents.load(popup_id);task=definitions[popup_id].handler or library.resolve(definitions[popup_id].task)
            library.documents[task.id]={"raw":document.raw,"layout":document.layout,"revision":document.revision}
    def start(self,task_id:str,mode:str,breakpoints:set[str]|None=None,execute_unlock:str|None=None,inputs=None,workflow='main',interrupts=None,as_workflow=False,document_kind='task',ensure_home_before=True,ensure_home_after=True,sensitive_values=None,lifecycle_node=None)->RunSession:
        run_mode=RunMode(mode)
        if run_mode==RunMode.EXECUTE and execute_unlock!=task_id:raise ValueError("execute 模式必须再次输入完整任务 ID")
        if type(ensure_home_before) is not bool or type(ensure_home_after) is not bool:raise ValueError('Scene 归家开关必须为 boolean')
        from ..workflow.library import WorkflowLibrary
        from ..workflow.parameters import main_arguments
        library=WorkflowLibrary.from_config(self.config) if self.config else WorkflowLibrary(self.tasks_root)
        scene=None
        if document_kind=='popup':
            if self.config is None:raise ValueError('没有弹窗目录配置')
            from .popup_documents import PopupDocumentService
            documents=PopupDocumentService(self.config.interrupts_path,self.tasks_root);document=documents.load(task_id)
            task=TaskDefinitionLoader().load_raw(document.raw,documents._root(task_id),allow_static=False);library.documents[task.id]={'raw':document.raw,'layout':document.layout,'revision':document.revision}
        elif document_kind=='scene' or task_id.startswith('scene.'):
            if self.config is None:raise ValueError('没有 Scene 目录配置')
            from .scene_documents import SceneDocumentService
            documents=SceneDocumentService(self.config.scenes_path,self.tasks_root)
            document=documents.load(task_id)
            task=TaskDefinitionLoader().load_raw(document.raw,documents._root(task_id),allow_static=False)
            library.documents[task.id]={'raw':document.raw,'layout':document.layout,'revision':document.revision}
            from ..scenes import SceneLoader
            scene=SceneLoader().load(self.config.scenes_path).scenes[task_id]
        else:task=library.resolve(task_id)
        library.validate(task,workflow)
        if not scene and workflow=='main' and not as_workflow:main_arguments(task,inputs)
        elif task.workflows[workflow].interface is not None:
            from ..workflow.parameters import bind_inputs
            bind_inputs(task.workflows[workflow].interface.get('inputs',{}),inputs or {})
        from ..orchestration.interrupts import load_interrupts,PopupRecognizer
        from ..orchestration.popup_handler import NestedPopupHandler
        definitions=load_interrupts(self.config.interrupts_path) if self.config else {}
        enabled=tuple(interrupts or ())
        if set(enabled)-set(definitions):raise ValueError('未知弹窗白名单')
        selected={k:definitions[k] for k in enabled}
        for definition in selected.values():library.validate(definition.handler or library.resolve(definition.task),definition.workflow)
        self._register_popup_documents(library,definitions,enabled)
        with self._lock:
            if self._active is not None:raise RuntimeError("已有设备运行作业，请先停止")
            session=RunSession(uuid.uuid4().hex,task_id,mode);session.sensitive_values={v for v in (sensitive_values or ()) if v is not None};session.controller=DebugController(self.sink)
            session.documents=library.documents
            self.lease.acquire(session.id)
            session.controller.set_breakpoints(breakpoints or set());session.confirmation=ConfirmationBroker(self.sink)
            self.sessions[session.id]=session;self._active=session.id
        def work():
            monitor=None
            session.status="running";self.sink.publish("run-started",run_id=session.id,task_id=task_id,mode=mode)
            if lifecycle_node:
                session.current_node_id=str(lifecycle_node["node_id"])
                session.lifecycle_trace=[{"node_id":session.current_node_id,"kind":lifecycle_node["kind"],"status":"running"}]
            try:
                try:context=self.context_factory(run_mode)
                except TypeError:context=self.context_factory()
                redacting_sink=_RedactingSink(self.sink,session.sensitive_values);session.controller.sink=redacting_sink;session.confirmation.sink=redacting_sink
                context.mode=run_mode;context.debug_controller=session.controller;context.event_sink=redacting_sink
                context.workflow_library=library
                session.context=context
                context.confirm=session.confirmation.request
                context.choose_scene=session.confirmation.choose_scene
                if getattr(context,'frame_source',None) is None and self.config is not None:
                    from ..frame import build_frame_source
                    context.frame_source=build_frame_source(
                        context.device,frame_mode=self.config.frame_source,
                        adb_path=self.config.adb_path,serial=self.config.serial,
                        width=self.config.width,height=self.config.height,
                        assets_dir=self.config.stream_assets_path,
                        event_sink=getattr(context,'event_sink',None),
                        allow_fallback=self.config.allow_runtime_fallback)
                if selected:
                    from ..orchestration.popup_monitor import PopupMonitor
                    from ..orchestration.arbiter import RuntimeArbiter
                    recognizer=PopupRecognizer(context.vision); recognizer.ocr_service=context.ocr_service
                    arbiter=RuntimeArbiter(context.preemption)
                    if getattr(context,'frame_source',None) is None:
                        from ..frame import OnDemandFrameSource
                        context.frame_source=OnDemandFrameSource(context.device)
                    nested=NestedPopupHandler(selected,library,recognizer,lambda:enabled,arbiter=arbiter)
                    nested.context=context
                    context.interrupt_checkpoint=nested.checkpoint
                    context.interrupt_action_gate=nested.action_gate
                    context.interrupt_arbiter=arbiter;context.interrupt_drain=lambda:nested.drain(context)
                    context.interrupt_push_scoped=nested.push_scoped;context.interrupt_pop_scoped=nested.pop_scoped
                    monitor=PopupMonitor(context.device,recognizer,selected,nested.active_enabled,arbiter=arbiter,observe=nested.observe,on_error=nested.monitor_failed,frame_source=context.frame_source,sustain_provider=nested.sustain_ids,event_sink=getattr(context,'event_sink',None));monitor.start()
                    nested.on_definitions_applied=lambda value:setattr(monitor,'definitions',value)
                    context.frame['popup_stage']='before-task';nested.drain(context)
                from ..orchestration import TaskRunner
                if scene:
                    session.result=WorkflowExecutor().run(task,context,workflow,function_inputs=inputs or {})
                    if session.result.status==TaskStatus.SKIPPED:
                        session.result=replace(session.result,status=TaskStatus.FAILED,message=session.result.message or 'Scene 恢复流程跳过本次，无法确认安全页面',home_verified=False)
                    elif run_mode!=RunMode.DRY_RUN and session.result.status.value in {'success','completed'}:
                        from ..scenes import SceneLoader,SceneRecognizer
                        if context.interrupt_drain:context.frame['popup_stage']='scene-recovery';context.interrupt_drain()
                        observation=SceneRecognizer(context.vision,SceneLoader().load(self.config.scenes_path),ocr_service=context.ocr_service).recognize(context.screenshot())
                        if observation.ambiguous or observation.primary!=(scene.parent or scene.id):raise ValueError('返回流程结束但未确认到达父场景')
                elif workflow!='main' or as_workflow:session.result=WorkflowExecutor().run(task,context,workflow,function_inputs=inputs or {})
                else:session.result=TaskRunner(context,recover_before=ensure_home_before,recover_after=ensure_home_after).run(task,inputs=inputs)
                if context.interrupt_drain and session.result.status in {TaskStatus.SUCCESS,TaskStatus.COMPLETED,TaskStatus.WAITING}:
                    context.frame['popup_stage']='after-task';context.interrupt_drain()
                session.status=session.result.status.value
                if lifecycle_node and session.result.status in {TaskStatus.SUCCESS,TaskStatus.COMPLETED,TaskStatus.ALREADY_DONE}:
                    outputs=session.result.outputs or {};output=lifecycle_node.get("output")
                    if output:
                        if output not in outputs:raise RuntimeError(f"节点 {session.current_node_id} 缺少路由输出 {output}")
                        value=outputs[output]
                        if lifecycle_node["kind"]=="identity-gate" and type(value) is not bool:raise RuntimeError(f"身份门禁 {session.current_node_id} 必须返回 boolean 输出 {output}")
                        route=str(value).lower() if type(value) is bool else str(value)
                    else:route="success"
                    routes=lifecycle_node.get("routes") or {};target=routes.get(route,routes.get("default"))
                    session.current_route=route
                    session.lifecycle_trace.append({"node_id":session.current_node_id,"kind":lifecycle_node["kind"],"status":"completed","outputs":outputs,"route":route,"next_node_id":target})
            except Exception as exc:
                session.status="failed";session.result={"message":str(exc)}
                if lifecycle_node:session.lifecycle_trace.append({"node_id":session.current_node_id,"kind":lifecycle_node["kind"],"status":"failed","error":str(exc)})
            finally:
                if monitor:monitor.stop()
                frame_source=getattr(context,'frame_source',None)
                if frame_source is not None and hasattr(frame_source,'close'):
                    try:frame_source.close()
                    except Exception:pass
                context.frame_source=None
                self.lease.release(session.id)
                self.sink.publish("run-finished",run_id=session.id,status=session.status,result="[REDACTED]" if session.sensitive_values else str(session.result))
                session.snapshot={**_redact(self.sink.snapshot(),session.sensitive_values),"current_node_id":session.current_node_id,"current_route":session.current_route,"lifecycle_trace":_redact(session.lifecycle_trace[-100:],session.sensitive_values)}
                with self._lock:
                    if self._active==session.id:self._active=None
        session.thread=threading.Thread(target=work,name=f"workbench-run-{session.id}",daemon=True);session.thread.start()
        return session
    def get(self,run_id:str)->RunSession:
        try:return self.sessions[run_id]
        except KeyError as exc:raise KeyError("运行会话不存在") from exc

    def start_lifecycle(self, graph, accounts, *, include_plan=False, plan_rounds=1, account_failure_policy="stop-all", mode="dry-run", sensitive_values=None, breakpoints=None, action_breakpoints=None, library=None, definitions=None, popup_ids=None):
        """Execute a finite account lifecycle queue in one debug session."""
        from ..orchestration.account_config import account_inputs, run_lifecycle_graph
        from ..orchestration.interrupts import load_interrupts
        from ..workflow.library import WorkflowLibrary
        accounts=list(accounts)
        if not accounts:raise ValueError("没有选择测试账号")
        if type(plan_rounds) is not int or isinstance(plan_rounds,bool) or not 1<=plan_rounds<=100:raise ValueError("方案测试轮数必须是 1 到 100 的整数")
        if account_failure_policy not in {"stop-all","continue-after-safe-exit"}:raise ValueError("account_failure_policy 必须为 stop-all 或 continue-after-safe-exit")
        definitions=definitions if definitions is not None else load_interrupts(self.config.interrupts_path) if self.config else {}
        library=library or (WorkflowLibrary.from_config(self.config) if self.config else WorkflowLibrary(self.tasks_root))
        self._register_popup_documents(library,definitions,popup_ids or ())
        with self._lock:
            if self._active is not None: raise RuntimeError("已有设备运行作业，请先停止")
            account_ids=[str(item["account_id"]) for item in accounts]
            session=RunSession(uuid.uuid4().hex,"account-lifecycle",mode);session.sensitive_values={v for v in (sensitive_values or ()) if v is not None};session.controller=DebugController(self.sink);session.confirmation=ConfirmationBroker(self.sink)
            session.account_ids=account_ids;session.include_plan=bool(include_plan);session.plan_rounds=plan_rounds;session.account_failure_policy=account_failure_policy;session.lifecycle_breakpoints=set(breakpoints or set());session.controller.set_breakpoints(set(action_breakpoints or set()));session.documents=library.documents
            session.account_runs=[{"account_id":item["account_id"],"account_name":item.get("account_name") or item["account_id"],"plan_id":(item.get("plan") or {}).get("id"),"status":"queued","current_node_id":None,"current_route":None,"lifecycle_trace":[],"warnings":[],"plan":{"status":"queued" if include_plan else "skipped","round":0,"rounds":plan_rounds,"tasks":[],"variables":[],"current_task":None}} for item in accounts]
            self.lease.acquire(session.id);self.sessions[session.id]=session;self._active=session.id
        def work():
            session.status="running";self.sink.publish("run-started",run_id=session.id,task_id=session.task_id,account_ids=account_ids,mode=mode)
            try:
                redacting_sink=_RedactingSink(self.sink,session.sensitive_values,{"run_id":session.id});session.controller.sink=redacting_sink;session.confirmation.sink=redacting_sink
                context=self.context_factory(RunMode(mode));context.mode=RunMode(mode);context.debug_controller=session.controller;context.event_sink=redacting_sink
                context.workflow_library=library;session.context=context
                context.confirm=session.confirmation.request;context.choose_scene=session.confirmation.choose_scene
                if getattr(context,'frame_source',None) is None and self.config is not None:
                    from ..frame import build_frame_source
                    context.frame_source=build_frame_source(
                        context.device,frame_mode=self.config.frame_source,
                        adb_path=self.config.adb_path,serial=self.config.serial,
                        width=self.config.width,height=self.config.height,
                        assets_dir=self.config.stream_assets_path,
                        event_sink=redacting_sink,
                        allow_fallback=self.config.allow_runtime_fallback)
                # 触控后端事件接到工作台主 sink（设备级、跨账号稳定，不随账号 sink 切换）
                from ..cli import bind_device_events
                bind_device_events(getattr(context, 'device', None), self.sink)
                for index,(target,state) in enumerate(zip(accounts,session.account_runs)):
                    session.current_account_id=str(target["account_id"]);state["status"]="running";state["position"]=index+1
                    debug_sink=RuntimeEventSink();debug_sink.publish("run-started",run_id=session.id,task_id=session.task_id,account_id=session.current_account_id,mode=mode);session.account_debug_sinks[session.current_account_id]=debug_sink
                    account_sink=_RedactingSink(_FanoutSink(self.sink,debug_sink),session.sensitive_values,{"run_id":session.id,"account_id":session.current_account_id})
                    context.event_sink=account_sink;session.controller.sink=account_sink;session.confirmation.sink=account_sink
                    credentials=target["credentials"]
                    def execute(binding,creds):
                        task=library.resolve(binding.task);library.validate(task,binding.workflow)
                        result=_run_lifecycle_workflow(context,library,task,binding.workflow,account_inputs(binding,creds),definitions,binding.interrupts)
                        if result.status not in {TaskStatus.SUCCESS,TaskStatus.COMPLETED,TaskStatus.ALREADY_DONE}:raise RuntimeError(result.message or "生命周期 Workflow 执行失败")
                        return result.outputs or {}
                    def lifecycle_node(node,kind,step):
                        session.current_node_id=state["current_node_id"]=str(node);session.current_route=state["current_route"]=None
                        item={"account_id":session.current_account_id,"node_id":str(node),"kind":kind,"step":step,"status":"running"};state["lifecycle_trace"].append(item);state["lifecycle_trace"][:]=state["lifecycle_trace"][-100:];session.lifecycle_trace.append(item);session.lifecycle_trace=session.lifecycle_trace[-100:]
                        session.controller.before_node(node,kind,{},force_pause=node in session.lifecycle_breakpoints,check_breakpoints=False)
                        account_sink.publish("lifecycle-node",node_id=node,kind=kind,step=step)
                    def lifecycle_node_after(node,kind,step,route):
                        session.current_node_id=state["current_node_id"]=str(node);session.current_route=state["current_route"]=str(route)
                        item={"account_id":session.current_account_id,"node_id":str(node),"kind":kind,"step":step,"route":route,"status":"completed"};state["lifecycle_trace"].append(item);state["lifecycle_trace"][:]=state["lifecycle_trace"][-100:];session.lifecycle_trace.append(item);session.lifecycle_trace=session.lifecycle_trace[-100:]
                        session.controller.after_node(node,kind,{"route":route,"step":step});account_sink.publish("lifecycle-node-after",node_id=node,kind=kind,step=step,route=route,status="completed")
                    def progress(round_number,snapshot):
                        state["plan"].update(status="running",round=round_number,tasks=[vars(item) for item in getattr(snapshot,'tasks',[])],variables=[vars(item) for item in getattr(snapshot,'variables',[])],current_task=getattr(snapshot,'current_task',None))
                    def run_plan():
                        state["plan"]["status"]="running"
                        result=_run_account_plan(context,library,definitions,target["plan"],plan_rounds,progress)
                        state["plan"].update(status="completed" if result.ok else "failed",round=plan_rounds,tasks=result.tasks,variables=result.variables,current_task=result.current_task)
                        if not result.completion_done:
                            pending=[item.get("task_name") or item.get("task_id") for item in result.tasks if item.get("complete_when") and not item.get("completion_source")]
                            state["warnings"].append("方案完成条件未全部满足"+("："+"、".join(filter(None,pending)) if pending else ""))
                        return result
                    result=run_lifecycle_graph(graph,credentials,execute,run_plan,rehearsal=not include_plan,continue_after_plan_failure=account_failure_policy=="continue-after-safe-exit",on_node=lifecycle_node,on_node_after=lifecycle_node_after,stop_requested=lambda:session.controller._stop)
                    state["status"]="failed" if result is not None and not result.ok else "completed"
                    if state["status"]=="failed":state["error"]=result.error or "账号方案执行失败"
                    state["debug_snapshot"]=_redact(debug_sink.snapshot(),session.sensitive_values);session.account_debug_sinks.pop(session.current_account_id,None)
                session.result={"accounts":session.account_runs}
                session.status="completed_with_errors" if any(item["status"]=="failed" for item in session.account_runs) else "completed"
            except Exception as exc:
                stopped=session.controller._stop;session.status="cancelled" if stopped else "failed";session.result={"message":str(exc)}
                current=next((item for item in session.account_runs if item["account_id"]==session.current_account_id),None)
                if current:
                    current["status"]="cancelled" if stopped else "failed";current["error"]=str(exc)
                    current["lifecycle_trace"].append({"account_id":session.current_account_id,"node_id":current.get("current_node_id"),"status":current["status"],"error":str(exc)})
                    sink=session.account_debug_sinks.pop(session.current_account_id,None)
                    if sink:current["debug_snapshot"]=_redact(sink.snapshot(),session.sensitive_values)
                for item in session.account_runs:
                    if item["status"]=="queued":item["status"]="skipped";item["error"]="用户停止，未执行" if stopped else "前序账号失败，未执行"
            finally:
                frame_source=getattr(context,'frame_source',None)
                if frame_source is not None and hasattr(frame_source,'close'):
                    try:frame_source.close()
                    except Exception:pass
                context.frame_source=None
                self.lease.release(session.id);self.sink.publish("run-finished",run_id=session.id,account_id=session.current_account_id,status=session.status,result="[REDACTED]");session.snapshot={**_redact(self.sink.snapshot(),session.sensitive_values),"current_node_id":session.current_node_id,"current_route":session.current_route,"lifecycle_trace":list(session.lifecycle_trace),"current_account_id":session.current_account_id,"account_runs":_redact(session.account_runs,session.sensitive_values)}
                with self._lock:
                    if self._active==session.id:self._active=None
        session.thread=threading.Thread(target=work,name=f"lifecycle-run-{session.id}",daemon=True);session.thread.start();return session
    def command(self,run_id:str,command:str,**data):
        session=self.get(run_id)
        if command=="continue":session.controller.continue_run()
        elif command=="pause":session.controller.request_pause()
        elif command=="step":session.controller.step_once()
        elif command=="breakpoints":session.controller.set_breakpoints(set(data.get("breakpoints") or []))
        elif command=="stop":
            session.controller.stop();session.confirmation.cancel()
            if session.context is not None:
                session.context.preemption.request("workbench-stop", 1000000)
        elif command=="confirm":session.confirmation.answer(str(data.get("confirmation_id")),data.get("accepted") is True,data.get("choice"))
        else:raise ValueError("未知调试命令")

    def close(self):
        if self._active is not None:
            session=self.get(self._active)
            self.command(session.id,"stop")
            if session.thread:session.thread.join(timeout=3)
