from __future__ import annotations
import threading, time, uuid
from dataclasses import dataclass, field
from typing import Any
from ..runtime import RunMode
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
    created_at:float=field(default_factory=time.time)

class RunManager:
    def __init__(self,tasks_root,context_factory,lease=None)->None:
        self.tasks_root=tasks_root;self.context_factory=context_factory;self.sink=RuntimeEventSink()
        self._lock=threading.RLock();self._active=None;self.sessions={}
        self.lease=lease or DeviceLease()
    def start(self,task_id:str,mode:str,breakpoints:set[str]|None=None,execute_unlock:str|None=None)->RunSession:
        run_mode=RunMode(mode)
        if run_mode==RunMode.EXECUTE and execute_unlock!=task_id:raise ValueError("execute 模式必须再次输入完整任务 ID")
        with self._lock:
            if self._active is not None:raise RuntimeError("已有设备运行作业，请先停止")
            session=RunSession(uuid.uuid4().hex,task_id,mode);session.controller=DebugController(self.sink)
            self.lease.acquire(session.id)
            session.controller.set_breakpoints(breakpoints or set());session.confirmation=ConfirmationBroker(self.sink)
            self.sessions[session.id]=session;self._active=session.id
        def work():
            session.status="running";self.sink.publish("run-started",run_id=session.id,task_id=task_id,mode=mode)
            try:
                try:context=self.context_factory(run_mode)
                except TypeError:context=self.context_factory()
                context.mode=run_mode;context.debug_controller=session.controller;context.event_sink=self.sink
                session.context=context
                context.confirm=session.confirmation.request
                context.choose_scene=session.confirmation.choose_scene
                task=TaskDefinitionLoader().load(self.tasks_root/task_id)
                from ..orchestration import TaskRunner
                session.result=TaskRunner(context).run(task);session.status=session.result.status.value
            except Exception as exc:
                session.status="failed";session.result={"message":str(exc)}
            finally:
                self.lease.release(session.id)
                self.sink.publish("run-finished",run_id=session.id,status=session.status,result=str(session.result))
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
