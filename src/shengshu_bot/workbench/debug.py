from __future__ import annotations
import queue, threading, time
import logging
from dataclasses import asdict, dataclass, is_dataclass
from typing import Any
from ..runtime import TaskCancelled

def _jsonable(value: Any) -> Any:
    if is_dataclass(value):return _jsonable(asdict(value))
    if isinstance(value,dict):return {str(key):_jsonable(item) for key,item in value.items()}
    if isinstance(value,(list,tuple)):return [_jsonable(item) for item in value]
    return value

@dataclass(frozen=True)
class RuntimeEvent:
    sequence:int
    type:str
    timestamp:float
    payload:dict[str,Any]

class RuntimeEventSink:
    def __init__(self)->None:
        self._lock=threading.RLock();self._sequence=0;self._subscribers=set()
        self._latest={};self._stack=[];self._nodes={};self._qualified_nodes={};self._variable_frames={}
        self._popup_stack=[];self._events=[]
    def publish(self,event_type:str,**payload:Any)->RuntimeEvent:
        with self._lock:
            payload=_jsonable(payload)
            if self._stack:
                payload={**{k:v for k,v in self._stack[-1].items() if k in {'task_id','workflow','frame_id'}},**payload}
            self._sequence+=1;event=RuntimeEvent(self._sequence,event_type,time.time(),payload)
            if event_type in {"run-started","run-finished","node-before","node-after","node-failed","popup-started","popup-finished","popup-detected","popup-queued","popup-stale-discarded","popup-blocked-stage"}:
                logging.getLogger("shengshu.workbench").info("%s %s",event_type,{key:payload[key] for key in ("run_id","task_id","node_id","status","message","popup_id","stage","latency_ms","success","error") if key in payload})
            if event_type=="run-started":self._latest={};self._stack=[];self._nodes={};self._qualified_nodes={};self._variable_frames={};self._popup_stack=[];self._events=[]
            self._latest[event_type]=payload
            history_payload={**payload}
            if event_type=="screenshot" and "image" in history_payload:history_payload["image"]="[LATEST_SCREENSHOT]"
            self._events.append({"sequence":event.sequence,"type":event.type,"timestamp":event.timestamp,"payload":history_payload});self._events=self._events[-100:]
            if event_type=="workflow-enter":
                self._stack.append(payload)
                if payload.get("frame_id"):self._variable_frames[payload["frame_id"]]={**payload,"active":True,"node_id":None,"node_type":None,"variables":{}}
            if event_type=="workflow-exit":
                if payload.get("frame_id") in self._variable_frames:self._variable_frames[payload["frame_id"]]["active"]=False
                if self._stack:self._stack.pop()
            if event_type in {'popup-started','popup-finished'}:self._popup_stack=list(payload.get('popup_stack',[]))
            if event_type in {"node-before","node-after","node-failed","node-skipped","paused"}:
                self._nodes[payload["node_id"]]=event_type
                key='/'.join(str(payload.get(k,'')) for k in ('task_id','workflow','frame_id','node_id'))
                self._qualified_nodes[key]={**payload,'state':event_type}
                frame=self._variable_frames.get(payload.get("frame_id"))
                if frame is not None:
                    frame.update(node_id=payload["node_id"],node_type=payload.get("node_type"),active=True)
                    if "variables" in payload:frame["variables"]=payload["variables"]
            for subscriber in tuple(self._subscribers):
                try:subscriber.put_nowait(event)
                except queue.Full:
                    # Sequence gaps tell slow clients to reload their snapshot.
                    try:subscriber.get_nowait()
                    except queue.Empty:pass
                    subscriber.put_nowait(event)
            return event
    def snapshot(self):
        with self._lock:return {"sequence":self._sequence,"latest":dict(self._latest),"call_stack":[p.get('workflow') for p in self._stack],"frames":list(self._stack),"variable_frames":[dict(frame) for frame in self._variable_frames.values()],"popup_stack":list(self._popup_stack),"nodes":dict(self._nodes),"qualified_nodes":dict(self._qualified_nodes),"events":list(self._events)}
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
        self._paused=False;self._step=False;self._stop=False;self._pause_requested=False
    def set_breakpoints(self,values:set[str])->None:
        with self._condition:self.breakpoints=set(values)
    @property
    def paused(self)->bool:
        with self._condition:return self._paused
    def before_node(self,node_id:str,node_type:str,snapshot:dict[str,Any],*,force_pause=False,check_breakpoints=True)->bool:
        self.sink.publish("node-before",node_id=node_id,node_type=node_type,variables=snapshot)
        with self._condition:
            must_pause=force_pause or check_breakpoints and node_id in self.breakpoints or self._step or self._pause_requested;self._step=False;self._pause_requested=False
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
    def request_pause(self)->None:
        with self._condition:self._pause_requested=True
    def stop(self)->None:
        with self._condition:self._stop=True;self._paused=False;self._condition.notify_all()
