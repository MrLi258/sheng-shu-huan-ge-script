from __future__ import annotations

import re
import time
import logging
import uuid
from dataclasses import dataclass,asdict
from typing import Any

import numpy as np

from ..extensions import VisionFunctionContext
from ..geometry import NormalizedRegion, PixelRegion, Point
from ..ocr import OcrError
from ..runtime import PreemptionRequested, RunMode, TaskContext, TaskResult, TaskStatus, TaskCancelled,TaskDeadlineExceeded
from ..vision import MatchResult, TemplateSpec
from .expressions import ExpressionEvaluator, ExpressionError
from .models import NodeDefinition, TaskDefinition, WorkflowReturn
from .values import ScreenPoint, ValueType, VariableError, VariableStore


class WorkflowError(RuntimeError): pass
class _Break(Exception): pass
class _Continue(Exception): pass
class _Returned(Exception):
    def __init__(self, value: WorkflowReturn): self.value = value


def _template_spec(task: TaskDefinition, template_id: str) -> TemplateSpec:
    item = task.templates[template_id]
    if item.region is None: region = NormalizedRegion(0, 0, 1, 1)
    else: region = NormalizedRegion(item.region.x/task.width, item.region.y/task.height, (item.region.x+item.region.width)/task.width, (item.region.y+item.region.height)/task.height)
    return TemplateSpec(item.id, item.file, item.id, region, item.threshold, (item.offset.x, item.offset.y))


def _intersects(start: Point, end: Point, region: PixelRegion) -> bool:
    steps = max(abs(end.x-start.x), abs(end.y-start.y), 1)
    return any(region.contains(Point(round(start.x+(end.x-start.x)*i/steps), round(start.y+(end.y-start.y)*i/steps))) for i in range(steps+1))


@dataclass
class _ExpressionFrame:
    screen: np.ndarray | None = None
    observed: bool = False


class WorkflowExecutor:
    def __init__(self, clock: Any | None = None):
        self.clock = clock
        self._task: TaskDefinition | None = None
        self._context: TaskContext | None = None
        self._steps: list[dict[str, Any]] = []
        self._call_depth = 0
        self._visual_producers: dict[str,NodeDefinition] = {}
        self._last_target_match=None

    @property
    def task(self) -> TaskDefinition: assert self._task is not None; return self._task
    @property
    def context(self) -> TaskContext: assert self._context is not None; return self._context

    def _sleep(self, seconds: float) -> None:
        deadline = self._now() + seconds
        while self._now() < deadline:
            before=self.context.interrupt_seconds
            self._checkpoint()
            deadline+=self.context.interrupt_seconds-before
            chunk = min(.1, deadline-self._now())
            if self.clock is not None: self.clock.sleep(chunk)
            else: time.sleep(chunk)

    def _checkpoint(self):
        self.context.preemption.checkpoint()
        if self.context.execution_deadline is not None:
            from datetime import datetime
            deadline=self.context.execution_deadline
            if datetime.now(deadline.tzinfo)>=deadline:raise TaskDeadlineExceeded('定时任务执行窗口已结束')
        if self.context.interrupt_checkpoint:self.context.interrupt_checkpoint(self)

    def _now(self) -> float:
        return self.clock.monotonic() if self.clock is not None else time.monotonic()

    def _screen(self) -> np.ndarray:
        screen = self.context.screenshot(); self.context.vision.validate_screen(screen); return screen

    def _matches(self, screen: np.ndarray, template_id: str) -> list[MatchResult]:
        if template_id not in self.task.templates: raise WorkflowError(f"未知模板: {template_id}")
        matches=self.context.vision.find_all(screen, _template_spec(self.task, template_id))
        if self.context.event_sink:self.context.event_sink.publish("matches",template_id=template_id,matches=[asdict(m) for m in matches])
        return matches

    def inspect_matches(self, task: TaskDefinition, context: TaskContext, screen: np.ndarray, template_id: str) -> list[MatchResult]:
        self._task, self._context = task, context
        return self._sort(self._matches(screen, template_id), "confidence-desc")

    @staticmethod
    def _sort(matches: list[MatchResult], order: str) -> list[MatchResult]:
        keys = {
            "confidence-desc": lambda m: (-m.confidence, m.center[1], m.center[0]),
            "top-to-bottom": lambda m: (m.center[1], m.center[0]),
            "bottom-to-top": lambda m: (-m.center[1], m.center[0]),
            "left-to-right": lambda m: (m.center[0], m.center[1]),
            "right-to-left": lambda m: (-m.center[0], m.center[1]),
        }
        if order not in keys: raise WorkflowError(f"未知匹配排序: {order}")
        return sorted(matches, key=keys[order])

    def _evaluate(self, source: Any) -> tuple[Any, bool]:
        frame = _ExpressionFrame()
        def screen():
            if frame.screen is None: frame.screen = self._screen()
            frame.observed = True; return frame.screen
        visual = {
            "matches": lambda template: bool(self._matches(screen(), str(template))),
            "count": lambda template: len(self._matches(screen(), str(template))),
            "contains": lambda scene: bool(self.context.scene_matcher and self.context.scene_matcher.contains(screen(), str(scene))),
        }
        value = ExpressionEvaluator(self.context.variables, visual).evaluate(source)
        if frame.observed: self.context.mark_visual_verification()
        return value, frame.observed

    def _forbidden(self) -> list[PixelRegion]:
        output = list(self.task.forbidden_regions)
        for item in self.context.forbidden_regions:
            x1,y1,x2,y2 = item.pixels(self.task.width, self.task.height)
            output.append(PixelRegion(x1,y1,x2-x1,y2-y1))
        return output

    def _point(self, node: NodeDefinition) -> ScreenPoint:
        self._last_target_match=None
        target = node.data.get("target") or {}
        if "variable" in target:
            name=str(target["variable"])
            point = self.context.variables.get(name)
            if not isinstance(point, ScreenPoint): raise WorkflowError(f"节点 {node.id} 目标变量不是 point")
            if point.screen_revision!=self.context.screen_revision and name in self._visual_producers:
                self._execute_node(self._visual_producers[name],0)
                point=self.context.variables.get(name)
            if point.screen_revision != self.context.screen_revision: raise WorkflowError(f"节点 {node.id} 坐标已过期")
            return point
        template_id = str(target.get("template", ""))
        screen = self._screen(); matches = self._matches(screen, template_id)
        selection = target.get("selection") or {}; matches = self._sort(matches, str(selection.get("order", "confidence-desc")))
        index = int(selection.get("index", 0))
        if index < 0 or index >= len(matches): raise WorkflowError(f"节点 {node.id} 匹配索引越界: {index}/{len(matches)}")
        self._last_target_match=matches[index]
        return ScreenPoint(*matches[index].center, self.context.screen_revision)

    def _action_allowed(self) -> None:
        self._checkpoint()
        if self.context.visual_debt: raise WorkflowError("上一个设备动作尚未通过新截图完成视觉验证")
        self.context.preemption.checkpoint()

    def _execute_node(self, node: NodeDefinition, loop_depth: int) -> None:
        self._checkpoint(); kind = node.type
        if kind == "noop": return
        if kind == "set":
            value, _ = self._evaluate(node.data.get("value")); self.context.variables.set(str(node.data["variable"]), value); return
        if kind == "sleep": self._sleep(float(node.data.get("seconds", 0))); return
        if kind == "assert":
            value, _ = self._evaluate(node.data.get("condition"))
            if not value: raise WorkflowError(str(node.data.get("message", f"断言失败: {node.id}")))
            return
        if kind == "if":
            value, _ = self._evaluate(node.data.get("condition"))
            if self.context.event_sink:
                for skipped in node.children["else" if value else "then"]:self.context.event_sink.publish("node-skipped",node_id=skipped.id)
            self._execute_nodes(node.children["then" if value else "else"], loop_depth); return
        if kind == "while":
            started = self._now(); maximum = int(node.data["max_iterations"]); duration = float(node.data["max_duration_seconds"])
            for iteration in range(maximum):
                if self.context.event_sink:self.context.event_sink.publish("loop-progress",node_id=node.id,iteration=iteration+1,max_iterations=maximum,remaining_seconds=max(0,duration-(self._now()-started)))
                if self._now()-started >= duration: break
                if "condition" in node.data:
                    value, _ = self._evaluate(node.data["condition"])
                    if not value: return
                try: self._execute_nodes(node.children["body"], loop_depth + 1)
                except _Continue: continue
                except _Break: return
            raise WorkflowError(f"循环 {node.id} 达到安全上限")
        if kind == "break": raise _Break()
        if kind == "continue": raise _Continue()
        if kind == "call-workflow":
            target=self.context.workflow_library.resolve(node.data['task']) if node.data.get('task') else self.task
            name=str(node.data['workflow'])
            inputs={k:self._evaluate(v)[0] for k,v in (node.data.get('inputs') or {}).items()}
            values=self.invoke(target,name,inputs)
            for key,variable in (node.data.get('outputs') or {}).items():self.context.variables.set(variable,values[key])
            return
        if kind == "ocr":
            if self.context.ocr_service is None: raise WorkflowError("未配置 OCR 服务")
            screen = self._screen()
            result = self.context.ocr_service.recognize(screen, node.data.get("region"), node.data.get("preprocess") or {})
            if self.context.event_sink:
                self.context.event_sink.publish("ocr", node_id=node.id, text=result.text, confidence=result.confidence)
            self.context.variables.set(str(node.data["output"]), result.text)
            self.context.variables.set(str(node.data["confidence_output"]), float(result.confidence))
            self.context.variables.set(str(node.data["accepted_output"]), result.confidence >= float(node.data.get("minimum_confidence", .8)))
            self.context.mark_visual_verification(); return
        if kind == "regex":
            source, _ = self._evaluate(node.data.get("input")); match = re.search(str(node.data.get("pattern", "")), str(source))
            self.context.variables.set(str(node.data["matched_output"]), match is not None)
            for group, spec in (node.data.get("groups") or {}).items():
                spec = spec or {}; value = match.group(group) if match is not None else None
                if value is None:
                    if "default" not in spec: raise WorkflowError(f"节点 {node.id} 捕获组 {group} 无值且没有 default")
                    value = str(spec["default"])
                self.context.variables.set(str(spec["output"]), str(value))
            return
        if kind == "match":
            target = node.data.get("target") or {}; screen = self._screen()
            matches = self._sort(self._matches(screen, str(target.get("template"))), str((target.get("selection") or {}).get("order", "confidence-desc")))
            name = str(node.data["output"]); definition = self.context.variables.definitions[name]
            index=int((target.get("selection") or {}).get("index",0))
            if definition.type==ValueType.MATCH_LIST:value=tuple(matches)
            elif not matches and index==0:value=None
            elif not 0<=index<len(matches):raise WorkflowError(f"节点 {node.id} 匹配索引越界: {index}/{len(matches)}")
            else:value=matches[index]
            self.context.variables.set(name,value)
            self.context.mark_visual_verification(); return
        if kind == "call":
            if self.context.extension_registry is None: raise WorkflowError("未配置视觉扩展注册表")
            screen = self._screen(); registration = self.context.extension_registry.get(self.task.id, str(node.data["function"]))
            inputs = {key: self._evaluate(value)[0] for key, value in (node.data.get("inputs") or {}).items()}
            fn_context = VisionFunctionContext(screen, self.context.screen_revision, self.task.root, self.context.variables.snapshot(), self.context.failure_directory)
            result = self.context.extension_registry.call(self.task.id, str(node.data["function"]), fn_context, inputs)
            if not result.success: raise WorkflowError(result.message or f"视觉函数 {node.data['function']} 失败")
            for returned, variable in (node.data.get("outputs") or {}).items():
                if returned not in registration.outputs or returned not in result.outputs: raise WorkflowError(f"视觉函数缺少输出: {returned}")
                if self.context.variables.definitions[str(variable)].type.value != registration.outputs[returned]: raise WorkflowError(f"视觉函数输出类型不兼容: {returned}")
                self.context.variables.set(str(variable), result.outputs[returned])
                if isinstance(result.outputs[returned],ScreenPoint):self._visual_producers[str(variable)]=node
            self.context.mark_visual_verification(); return
        if kind == "click":
            self._action_allowed(); point = self._point(node)
            if any(item.contains(Point(point.x, point.y)) for item in self._forbidden()): raise WorkflowError(f"点击 ({point.x},{point.y}) 位于禁区")
            if self.context.mode == RunMode.DRY_RUN: return
            if self.context.event_sink:
                self.context.event_sink.publish("action-proposed",node_id=node.id,kind="click",point={"x":point.x,"y":point.y},forbidden=False,
                    template=asdict(self._last_target_match) if self._last_target_match else None,forbidden_regions=[asdict(r) for r in self._forbidden()])
            if self.context.mode == RunMode.CONFIRM and not self.context.confirm(f"任务 {self.task.id} 节点 {node.id} 点击 ({point.x},{point.y})，是否执行？[y/N] "): raise TaskCancelled("用户取消")
            if self.context.mode == RunMode.CONFIRM:
                self._checkpoint()
                self.context.invalidate_visual_state()
                point = self._point(node)
                if any(item.contains(Point(point.x, point.y)) for item in self._forbidden()):
                    raise WorkflowError("重新定位的点击坐标位于禁区")
            self.context.preemption.checkpoint(); self.context.device.tap(point.x, point.y); self.context.mark_device_action(); return
        if kind == "input-text":
            from ..device import validate_input_text
            self._action_allowed();value,_=self._evaluate(node.data["value"])
            clear=node.data.get("clear_existing",True);submit=str(node.data.get("submit","none"))
            validate_input_text(value,submit)
            if self.context.mode == RunMode.DRY_RUN:return
            if self.context.event_sink:self.context.event_sink.publish("action-proposed",node_id=node.id,kind="input-text",text=value,length=len(value),clear_existing=clear,submit=submit)
            if self.context.mode == RunMode.CONFIRM and not self.context.confirm(f"任务 {self.task.id} 节点 {node.id} 输入 {value!r}，是否执行？[y/N] "):raise TaskCancelled("用户取消")
            self.context.preemption.checkpoint();self.context.device.input_text(value,clear,submit);self.context.mark_device_action();return
        if kind == "swipe":
            self._action_allowed(); start_raw, end_raw = node.data.get("start") or {}, node.data.get("end") or {}
            start, end = Point(int(start_raw["x"]), int(start_raw["y"])), Point(int(end_raw["x"]), int(end_raw["y"]))
            if any(_intersects(start, end, item) for item in self._forbidden()): raise WorkflowError("滑动轨迹穿过禁区")
            release = node.data.get('release_point')
            if release and any(_intersects(end,Point(release['x'],release['y']),item) for item in self._forbidden()):raise WorkflowError('释放拖动轨迹穿过禁区')
            if self.context.mode == RunMode.DRY_RUN: return
            if self.context.event_sink:
                self._screen()
                self.context.event_sink.publish("action-proposed",node_id=node.id,kind="swipe",start={"x":start.x,"y":start.y},end={"x":end.x,"y":end.y},duration_ms=int(node.data.get("duration_ms",500)),tap_at_end=node.data.get('tap_at_end',False),end_hold_ms=node.data.get('end_hold_ms',0),release_point=node.data.get('release_point'),release_duration_ms=node.data.get('release_duration_ms',500),forbidden=False)
            hold = node.data.get('end_hold_ms',0)
            extra = (f'，随后重新按住终点 {hold} 毫秒再松开（可能触发长按）' if hold else '，随后额外点击终点（可能误触）') if node.data.get('tap_at_end') else ''
            if release:extra=f'，随后从终点拖至 ({release["x"]},{release["y"]}) 释放，持续 {node.data.get("release_duration_ms",500)} 毫秒'
            if self.context.mode == RunMode.CONFIRM and not self.context.confirm(f"任务 {self.task.id} 节点 {node.id} 滑动{extra}，是否执行？[y/N] "): raise TaskCancelled("用户取消")
            self.context.preemption.checkpoint(); self.context.device.swipe(start.x,start.y,end.x,end.y,int(node.data.get("duration_ms",500))); self.context.mark_device_action()
            if node.data.get('tap_at_end') or release:
                self.context.preemption.checkpoint()
                if release:
                    self.context.device.swipe(end.x,end.y,release['x'],release['y'],node.data.get('release_duration_ms',500))
                elif hold:
                    self.context.device.swipe(end.x,end.y,end.x,end.y,hold)
                else:
                    self.context.device.tap(end.x,end.y)
                self.context.mark_device_action()
            return
        if kind == "wait-until":
            deadline = self._now()+float(node.data.get("timeout_seconds",10)); interval=float(node.data.get("poll_interval_seconds",.5))
            interrupt_time=self.context.interrupt_seconds
            iteration=0
            while self._now() <= deadline:
                self._sleep(interval)
                deadline+=self.context.interrupt_seconds-interrupt_time
                interrupt_time=self.context.interrupt_seconds
                if self._now() > deadline:break
                iteration+=1
                if self.context.event_sink:self.context.event_sink.publish("wait-progress",node_id=node.id,iteration=iteration,remaining_seconds=max(0,deadline-self._now()))
                value, observed = self._evaluate(node.data.get("condition"))
                if value:
                    if observed: self.context.mark_visual_verification()
                    return
            raise WorkflowError(f"节点 {node.id} 等待条件超时")
        if kind == "return":
            if self.context.visual_debt: raise WorkflowError("设备动作后尚未视觉验证，不能返回")
            value = node.data.get("value") or {}; status = str(value.get("status", "success"))
            retry = self._evaluate(value["retry_after_seconds"])[0] if "retry_after_seconds" in value else None
            raise _Returned(WorkflowReturn(status, float(retry) if retry is not None else None, str(value.get("message", "")),{k:self._evaluate(v)[0] for k,v in (value.get('outputs') or {}).items()}))
        if kind == "fail": raise WorkflowError(str(node.data.get("message", f"节点 {node.id} 主动失败")))
        raise WorkflowError(f"未实现节点类型: {kind}")

    def _execute_nodes(self, nodes: tuple[NodeDefinition, ...], loop_depth: int = 0) -> None:
        for node in nodes:
            self._steps.append({"id": node.id, "type": node.type,**self.context.frame})
            controller = self.context.debug_controller
            if controller and controller.before_node(node.id, node.type, self.context.variables.snapshot()):
                self.context.invalidate_visual_state()
            try:
                self._execute_node(node, loop_depth)
            except (_Returned, _Break, _Continue):
                if controller: controller.after_node(node.id, node.type, self.context.variables.snapshot())
                raise
            except Exception as exc:
                if self.context.event_sink:
                    self.context.event_sink.publish("node-failed", node_id=node.id, message=str(exc))
                raise
            else:
                if controller: controller.after_node(node.id, node.type, self.context.variables.snapshot())

    def _call_workflow(self, name: str) -> None:
        if self._call_depth >= 16: raise WorkflowError("工作流调用超过 16 层")
        self._call_depth += 1
        previous=self.context.frame
        self.context.frame={'task_id':self.task.id,'workflow':name,'frame_id':uuid.uuid4().hex}
        if self.context.event_sink:self.context.event_sink.publish("workflow-enter",**self.context.frame,depth=self._call_depth)
        try: self._execute_nodes(self.task.workflows[name].steps)
        finally:
            if self.context.event_sink:self.context.event_sink.publish("workflow-exit",**self.context.frame,depth=self._call_depth)
            self.context.frame=previous
            self._call_depth -= 1

    def invoke(self, task, name, inputs=None, isolated=False):
        from .parameters import bind_inputs, workflow_variables, scalar
        signature=task.workflows[name].interface or {}
        definitions=workflow_variables(task.variables,name,signature)
        values=bind_inputs(signature.get('inputs',{}),inputs or {})
        saved=self._task,self.context.variables,self._visual_producers
        self._task=task;self.context.variables=VariableStore(definitions);self._visual_producers={}
        try:
            for key,value in values.items():self.context.variables.set(key,value)
            try:self._call_workflow(name);returned=WorkflowReturn('success')
            except _Returned as exc:returned=exc.value
            if returned.status not in {'success','completed'}:raise WorkflowError(returned.message or f'子工作流返回 {returned.status}')
            if self.context.visual_debt:raise WorkflowError('子工作流设备动作尚未视觉验证')
            outputs=(signature or {}).get('outputs',{})
            if set(returned.outputs)!=set(outputs):raise WorkflowError('子工作流返回字段与声明不一致')
            return {k:scalar(returned.outputs[k],v['type'],k) for k,v in outputs.items()}
        finally:
            self._task,self.context.variables,self._visual_producers=saved

    def run(self, task: TaskDefinition, context: TaskContext, workflow: str = "main", inputs=None, function_inputs=None,
            variable_values=None,on_variable_set=None) -> TaskResult:
        from .library import WorkflowLibrary
        from .parameters import user_values, main_arguments, workflow_variables, bind_inputs
        injected=user_values(task,inputs) if workflow=='main' and function_inputs is None else {}
        if workflow=='main' and function_inputs is None:main_arguments(task,inputs)
        if context.workflow_library is None:context.workflow_library=WorkflowLibrary(task.root.parent,{task.id:task})
        context.workflow_library.validate(task,workflow)
        self._task, self._context, self._steps, self._call_depth = task, context, [], 0
        self._visual_producers={}
        context.variables = VariableStore(workflow_variables(task.variables,workflow,task.workflows[workflow].interface),variable_values,on_variable_set); context.visual_debt = False; context.screen_revision = 0; context.last_screen = None
        for key,value in injected.items():context.variables.set(key,value)
        try:
            signature=task.workflows[workflow].interface or {}
            arguments=main_arguments(task,inputs) if workflow=='main' and function_inputs is None else bind_inputs(signature.get('inputs',{}),function_inputs or {})
            for key,value in arguments.items():context.variables.set(key,value)
            self._call_workflow(workflow)
            if context.visual_debt: raise WorkflowError("设备动作后尚未视觉验证")
            returned = WorkflowReturn("success")
        except _Returned as exc: returned = exc.value
        except TaskCancelled as exc:return TaskResult(TaskStatus.CANCELLED,str(exc),workflow,len(self._steps),tuple(self._steps))
        except PreemptionRequested as exc:
            status=TaskStatus.CANCELLED if exc.reason=='workbench-stop' else TaskStatus.PREEMPTED
            return TaskResult(status,str(exc),workflow,len(self._steps),tuple(self._steps))
        except TaskDeadlineExceeded as exc:return TaskResult(TaskStatus.TIMEOUT,str(exc),workflow,len(self._steps),tuple(self._steps))
        except (WorkflowError, ExpressionError, VariableError, OcrError, KeyError, ValueError, TypeError, RuntimeError) as exc:
            path=None
            try:
                screen=context.last_screen if context.last_screen is not None else context.screenshot()
                path=context.save_failure(screen,f"{task.id}-failed")
            except Exception as capture_error:logging.getLogger("shengshu.workflow").warning("失败现场无法保存: %s",capture_error)
            logging.getLogger("shengshu.workflow").error("task=%s workflow=%s node=%s error=%s screenshot=%s",task.id,workflow,self._steps[-1]["id"] if self._steps else "",exc,path)
            return TaskResult(TaskStatus.FAILED, f"{exc}" + (f"；截图: {path}" if path else ""), workflow, len(self._steps), tuple(self._steps))
        mapping = {"completed": TaskStatus.COMPLETED, "waiting": TaskStatus.WAITING, "skipped": TaskStatus.SKIPPED, "success": TaskStatus.SUCCESS, "failed": TaskStatus.FAILED}
        status = mapping.get(returned.status, TaskStatus.FAILED)
        return TaskResult(status, returned.message or returned.status, workflow, len(self._steps), tuple(self._steps), returned.retry_after_seconds)

