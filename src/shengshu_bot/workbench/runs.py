from __future__ import annotations
import threading, time, uuid
from dataclasses import dataclass, field, replace
from typing import Any
from ..runtime import RunMode, TaskStatus
from ..workflow import TaskDefinitionLoader, WorkflowExecutor
from .debug import DebugController, RuntimeEventSink
from .security import DeviceLease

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
    created_at:float=field(default_factory=time.time)

class RunManager:
    def __init__(self,tasks_root,context_factory,lease=None,config=None)->None:
        self.tasks_root=tasks_root;self.context_factory=context_factory;self.sink=RuntimeEventSink()
        self._lock=threading.RLock();self._active=None;self.sessions={}
        self.lease=lease or DeviceLease()
        self.config=config
    def start(self,task_id:str,mode:str,breakpoints:set[str]|None=None,execute_unlock:str|None=None,inputs=None,workflow='main',interrupts=None,as_workflow=False,document_kind='task',ensure_home_before=True,ensure_home_after=True)->RunSession:
        run_mode=RunMode(mode)
        if run_mode==RunMode.EXECUTE and execute_unlock!=task_id:raise ValueError("execute 模式必须再次输入完整任务 ID")
        if type(ensure_home_before) is not bool or type(ensure_home_after) is not bool:raise ValueError('Scene 归家开关必须为 boolean')
        from ..workflow.library import WorkflowLibrary
        from ..workflow.parameters import main_arguments
        library=WorkflowLibrary(self.tasks_root)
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
        with self._lock:
            if self._active is not None:raise RuntimeError("已有设备运行作业，请先停止")
            session=RunSession(uuid.uuid4().hex,task_id,mode);session.controller=DebugController(self.sink)
            session.documents=library.documents
            self.lease.acquire(session.id)
            session.controller.set_breakpoints(breakpoints or set());session.confirmation=ConfirmationBroker(self.sink)
            self.sessions[session.id]=session;self._active=session.id
        def work():
            monitor=None
            session.status="running";self.sink.publish("run-started",run_id=session.id,task_id=task_id,mode=mode)
            try:
                try:context=self.context_factory(run_mode)
                except TypeError:context=self.context_factory()
                context.mode=run_mode;context.debug_controller=session.controller;context.event_sink=self.sink
                context.workflow_library=library
                session.context=context
                context.confirm=session.confirmation.request
                context.choose_scene=session.confirmation.choose_scene
                if selected:
                    from ..orchestration.popup_monitor import PopupMonitor
                    recognizer=PopupRecognizer(context.vision)
                    nested=NestedPopupHandler(selected,library,recognizer,lambda:enabled)
                    context.interrupt_checkpoint=nested.checkpoint
                    monitor=PopupMonitor(context.device,recognizer,selected,lambda:enabled,observe=nested.observe,on_error=lambda error:setattr(nested,'error',error));monitor.start()
                from ..orchestration import TaskRunner
                if scene:
                    session.result=WorkflowExecutor().run(task,context,workflow,function_inputs=inputs or {})
                    if session.result.status==TaskStatus.SKIPPED:
                        session.result=replace(session.result,status=TaskStatus.FAILED,message=session.result.message or 'Scene 恢复流程跳过本次，无法确认安全页面',home_verified=False)
                    elif run_mode!=RunMode.DRY_RUN and session.result.status.value in {'success','completed'}:
                        from ..scenes import SceneLoader,SceneRecognizer
                        observation=SceneRecognizer(context.vision,SceneLoader().load(self.config.scenes_path)).recognize(context.screenshot())
                        if observation.ambiguous or observation.primary!=(scene.parent or scene.id):raise ValueError('返回流程结束但未确认到达父场景')
                elif workflow!='main' or as_workflow:session.result=WorkflowExecutor().run(task,context,workflow,function_inputs=inputs or {})
                else:session.result=TaskRunner(context,recover_before=ensure_home_before,recover_after=ensure_home_after).run(task,inputs=inputs)
                session.status=session.result.status.value
            except Exception as exc:
                session.status="failed";session.result={"message":str(exc)}
            finally:
                if monitor:monitor.stop()
                self.lease.release(session.id)
                self.sink.publish("run-finished",run_id=session.id,status=session.status,result=str(session.result))
                session.snapshot=self.sink.snapshot()
                with self._lock:
                    if self._active==session.id:self._active=None
        session.thread=threading.Thread(target=work,name=f"workbench-run-{session.id}",daemon=True);session.thread.start()
        return session
    def get(self,run_id:str)->RunSession:
        try:return self.sessions[run_id]
        except KeyError as exc:raise KeyError("运行会话不存在") from exc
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
