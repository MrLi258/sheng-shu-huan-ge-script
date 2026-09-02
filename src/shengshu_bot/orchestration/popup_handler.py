from __future__ import annotations

from pathlib import Path
import time
from threading import RLock

from ..runtime import TaskContext, TaskResult, TaskStatus
from ..workflow import TaskDefinitionLoader, WorkflowExecutor
from .interrupts import PopupDefinition
from .interrupts import PopupRecognizer
from ..workflow.executor import WorkflowError
from ..runtime import RunMode

class NestedPopupHandler:
    """The monitor supplies evidence; only the workflow thread invokes handlers."""
    def __init__(self,definitions,library,recognizer,enabled,clock=time.monotonic):
        self.definitions,self.library,self.recognizer,self.enabled=definitions,library,recognizer,enabled
        self.clock=clock;self.lock=RLock();self.hits={};self.episodes={};self.pending={};self.cooldown={};self.batch=0;self.stack=[];self.chain_started=0
        self.error=None;self.staged_definitions=None;self.on_definitions_applied=None
        for definition in definitions.values():
            task=definition.handler or library.resolve(definition.task);library.validate(task,definition.workflow)
            signature=task.workflows[definition.workflow].interface
            if signature is not None:
                from ..workflow.parameters import bind_inputs
                bind_inputs(signature.get('inputs',{}),{})

    def stage_definitions(self,definitions):
        for definition in definitions.values():
            task=definition.handler or self.library.resolve(definition.task);self.library.validate(task,definition.workflow)
        with self.lock:self.staged_definitions=definitions

    def observe(self,found):
        now=self.clock()
        with self.lock:
            self.batch+=1;seen={d.id for d,_ in found}
            for key in tuple(self.hits):
                if key not in seen:
                    self.hits.pop(key,None);self.episodes.pop(key,None);self.pending.pop(key,None)
            for definition,_ in found:
                key=definition.id
                self.hits[key]=self.hits.get(key,0)+1
                if key not in self.episodes and self.hits[key]>=definition.stable_hits:
                    self.episodes[key]=self.batch
                if key in self.episodes and now>=self.cooldown.get(key,0) and all(key!=active for active,_ in self.stack):
                    self.pending.setdefault(key,self.episodes[key])

    def checkpoint(self,executor):
        context=executor.context;context.preemption.checkpoint();now=self.clock()
        with self.lock:
            if self.staged_definitions is not None and not self.stack:
                self.definitions=self.staged_definitions;self.staged_definitions=None
                self.hits.clear();self.episodes.clear();self.pending.clear()
                if self.on_definitions_applied:self.on_definitions_applied(self.definitions)
        if self.error:
            context.automation_blocked=True
            raise WorkflowError('弹窗检测失败，停止自动化: '+self.error)
        if self.stack:
            if now-self.chain_started>min(self.definitions[k].chain_timeout_seconds for k,_ in self.stack):raise WorkflowError('弹窗链达到安全时长上限')
            if any(now-start>self.definitions[k].timeout_seconds for k,start in self.stack):raise WorkflowError('弹窗处理超时')
        if context.debug_controller and context.debug_controller.paused:return
        if context.mode==RunMode.DRY_RUN:return
        with self.lock:
            active={k for k,_ in self.stack}
            candidates=[k for k in self.pending if k not in active and k in self.enabled()]
            if not candidates:return
            order={k:i for i,k in enumerate(self.definitions)}
            key=min(candidates,key=lambda k:(-self.pending[k],-self.definitions[k].priority,order[k]))
            self.pending.pop(key,None)
        definition=self.definitions[key]
        if len(self.stack)>=min([definition.max_depth,*[self.definitions[k].max_depth for k,_ in self.stack]]):raise WorkflowError('弹窗嵌套达到安全深度上限')
        # Never click from monitor evidence. Reconfirm the candidate on a new image.
        if not self.recognizer.detect(context.screenshot(),self.definitions,(key,)):return
        outer=not self.stack;started=self.clock()
        if outer:self.chain_started=started
        self.stack.append((key,started));debt=context.visual_debt;context.visual_debt=False
        if context.event_sink:context.event_sink.publish('popup-started',popup_id=key,popup_stack=[k for k,_ in self.stack])
        success=False
        try:
            executor.invoke(definition.handler or self.library.resolve(definition.task),definition.workflow,isolated=True)
            self.checkpoint(executor)
            if self.recognizer.detect(context.screenshot(),self.definitions,(key,)):raise WorkflowError(f'弹窗 {key} 处理后仍存在')
            success=True
            with self.lock:
                self.cooldown[key]=self.clock()+definition.cooldown_seconds
                self.episodes.pop(key,None);self.hits.pop(key,None);self.pending.pop(key,None)
        finally:
            if not success:context.automation_blocked=True
            self.stack.pop();context.visual_debt=debt;context.invalidate_visual_state()
            if outer:context.interrupt_seconds+=self.clock()-started
            if context.event_sink:context.event_sink.publish('popup-finished',popup_id=key,success=success,popup_stack=[k for k,_ in self.stack])


class PopupHandler:
    def __init__(self, definitions: dict[str, PopupDefinition], tasks_root: Path):
        self.definitions = definitions
        self.tasks_root = tasks_root
        self.loader = TaskDefinitionLoader()
        self._handling: set[str] = set()

    def handle(self, popup_id: str, context: TaskContext) -> TaskResult:
        definition = self.definitions.get(popup_id)
        if definition is None:
            return TaskResult(TaskStatus.FAILED, f"未知弹窗: {popup_id}")
        if popup_id in self._handling:
            return TaskResult(TaskStatus.FAILED, f"拒绝递归处理弹窗: {popup_id}")
        self._handling.add(popup_id)
        try:
            task = definition.handler or self.loader.load(self.tasks_root / definition.task)
            return WorkflowExecutor().run(task, context, definition.workflow)
        finally:
            self._handling.discard(popup_id)
