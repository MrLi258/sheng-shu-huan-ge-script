from __future__ import annotations
import queue, threading, time
import logging
from dataclasses import dataclass
from typing import Any
from ..runtime import TaskCancelled

@dataclass(frozen=True)
class RuntimeEvent:
    sequence:int
    type:str
    timestamp:float
    payload:dict[str,Any]

class RuntimeEventSink:
    def __init__(self)->None:
        self._lock=threading.RLock();self._sequence=0;self._subscribers=set()
        self._latest={};self._stack=[];self._nodes={}
    def publish(self,event_type:str,**payload:Any)->RuntimeEvent:
        with self._lock:
            self._sequence+=1;event=RuntimeEvent(self._sequence,event_type,time.time(),payload)
            if event_type in {"run-started","run-finished","node-before","node-after","node-failed","popup-started","popup-finished"}:
                logging.getLogger("shengshu.workbench").info("%s %s",event_type,{key:payload[key] for key in ("run_id","task_id","node_id","status","message") if key in payload})
            if event_type=="run-started":self._latest={};self._stack=[];self._nodes={}
            self._latest[event_type]=payload
            if event_type=="workflow-enter":self._stack.append(payload.get("workflow"))
            if event_type=="workflow-exit" and self._stack:self._stack.pop()
            if event_type in {"node-before","node-after","node-failed","node-skipped","paused"}:self._nodes[payload["node_id"]]=event_type
            for subscriber in tuple(self._subscribers):
                try:subscriber.put_nowait(event)
                except queue.Full:
                    # Sequence gaps tell slow clients to reload their snapshot.
                    try:subscriber.get_nowait()
                    except queue.Empty:pass
                    subscriber.put_nowait(event)
            return event
    def snapshot(self):
        with self._lock:return {"sequence":self._sequence,"latest":dict(self._latest),"call_stack":list(self._stack),"nodes":dict(self._nodes)}
    def subscribe(self):
        target=queue.Queue(maxsize=32)
        with self._lock:self._subscribers.add(target)
        return target
    def unsubscribe(self,target)->None:
        with self._lock:self._subscribers.discard(target)

class DebugStopped(TaskCancelled):pass

class DebugController:
    def __init__(self,sink:RuntimeEventSink|None=None)->None:
        self.sink=sink or RuntimeEventSink();self.breakpoints=set();self._condition=threading.Condition()
        self._paused=False;self._step=False;self._stop=False
    def set_breakpoints(self,values:set[str])->None:
        with self._condition:self.breakpoints=set(values)
    @property
    def paused(self)->bool:
        with self._condition:return self._paused
    def before_node(self,node_id:str,node_type:str,snapshot:dict[str,Any])->bool:
        self.sink.publish("node-before",node_id=node_id,node_type=node_type,variables=snapshot)
        with self._condition:
            must_pause=node_id in self.breakpoints or self._step;self._step=False
            if not must_pause:
                if self._stop:raise DebugStopped("用户停止调试")
                return False
            self._paused=True;self.sink.publish("paused",node_id=node_id,node_type=node_type,variables=snapshot)
            while self._paused and not self._stop:self._condition.wait()
            if self._stop:raise DebugStopped("用户停止调试")
            return True
    def after_node(self,node_id:str,node_type:str,snapshot:dict[str,Any])->None:
        self.sink.publish("node-after",node_id=node_id,node_type=node_type,variables=snapshot)
    def continue_run(self)->None:
        with self._condition:self._paused=False;self._condition.notify_all()
    def step_once(self)->None:
        with self._condition:self._step=True;self._paused=False;self._condition.notify_all()
    def stop(self)->None:
        with self._condition:self._stop=True;self._paused=False;self._condition.notify_all()
