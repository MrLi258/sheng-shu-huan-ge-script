from __future__ import annotations

import re
import time
import logging
import uuid
from dataclasses import dataclass,asdict,replace
from typing import Any

import numpy as np

from ..extensions import VisionFunctionContext
from ..device import DeviceError
from ..geometry import NormalizedRegion, PixelRegion, Point
from ..ocr import OcrError
from ..runtime import PreemptionRequested, RunMode, TaskContext, TaskResult, TaskStatus, TaskCancelled,TaskDeadlineExceeded
from ..vision import MatchResult, TemplateSpec, VisionError
from .expressions import ExpressionEvaluator, ExpressionError
from .models import NodeDefinition, TaskDefinition, WorkflowReturn
from .values import ScreenPoint, ValueType, VariableDefinition, VariableError, VariableStore


class WorkflowError(RuntimeError): pass
class _Break(Exception): pass
class _Continue(Exception): pass
class _CandidateMissing(WorkflowError): pass
class _Returned(Exception):
    def __init__(self, value: WorkflowReturn): self.value = value
class _SkipTask(Exception): pass

# 动作前门禁（spec 007 US1）单节点最多连续中断次数，超过即 fail-closed，杜绝画面长期不干净时死循环
ACTION_GATE_MAX_ATTEMPTS = 10
# OCR 命中块点击前复核：在原框四周外扩的像素边距，容忍文字框检测抖动，避免框线切字
OCR_RECHECK_MARGIN = 12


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

@dataclass
class _CandidateLoop:
    node_id: str
    item_name: str
    source: tuple[MatchResult, ...]
    radius: int
    on_missing: str
    current: dict[int, MatchResult]
    processed: set[int]
    active_index: int = -1


class WorkflowExecutor:
    def __init__(self, clock: Any | None = None):
        self.clock = clock
        self._task: TaskDefinition | None = None
        self._context: TaskContext | None = None
        self._steps: list[dict[str, Any]] = []
        self._call_depth = 0
        self._visual_producers: dict[str,NodeDefinition] = {}
        self._last_target_match=None
        self._last_ocr_target=None
        self._candidate_loops: list[_CandidateLoop] = []
        self._executed_ocr_outputs: set[str] = set()
        self._previous_node: NodeDefinition | None = None
        self._current_node: NodeDefinition | None = None
        self._retry_attempts: dict[str,int] = {}

    def _retry(self, node: NodeDefinition, attempt: int, reason: str, wait: bool = True) -> bool:
        retry=node.data.get("retry")
        if not retry or attempt>=int(retry["max_retries"]):
            if retry and self.context.event_sink:self.context.event_sink.publish("retry-exhausted",node_id=node.id,attempt=attempt+1,total_attempts=int(retry["max_retries"])+1,reason=reason)
            return False
        interval=float(retry["interval_seconds"])
        if self.context.event_sink:self.context.event_sink.publish("node-retry",node_id=node.id,attempt=attempt+2,total_attempts=int(retry["max_retries"])+1,interval_seconds=interval,reason=reason)
        if wait:self._sleep(interval)
        return True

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
            remaining = deadline-self._now()
            if remaining <= 0: break
            chunk = min(.1, remaining)
            if self.clock is not None: self.clock.sleep(chunk)
            else: time.sleep(chunk)

    def _checkpoint(self):
        self.context.preemption.checkpoint(defer_scheduled=True)
        if self.context.interrupt_checkpoint:self.context.interrupt_checkpoint(self)
        self.context.preemption.checkpoint(defer_scheduled=self.context.popup_active)
        if self.context.execution_deadline is not None:
            from datetime import datetime
            deadline=self.context.execution_deadline
            if datetime.now(deadline.tzinfo)>=deadline:raise TaskDeadlineExceeded('定时任务执行窗口已结束')

    def _now(self) -> float:
        return self.clock.monotonic() if self.clock is not None else time.monotonic()

    def _screen(self) -> np.ndarray:
        screen = self.context.screenshot(); self.context.vision.validate_screen(screen); return screen

    def _current_screen(self) -> np.ndarray:
        if self.context.last_screen is not None:return self.context.last_screen
        return self._screen()

    def _lossless_screen(self) -> np.ndarray:
        # 颜色敏感 OCR：取无损 screencap，绕过帧源 JPEG 恒为 4:2:0 的色度子采样
        screen = self.context.screenshot_lossless()
        self.context.vision.validate_screen(screen); return screen

    def _matches(self, screen: np.ndarray, template_id: str, region: PixelRegion | None = None) -> list[MatchResult]:
        if template_id not in self.task.templates: raise WorkflowError(f"未知模板: {template_id}")
        search=(region.x,region.y,region.x+region.width,region.y+region.height) if region is not None else None
        matches=[replace(item,screen_revision=self.context.screen_revision) for item in self.context.vision.find_all(screen, _template_spec(self.task, template_id),region=search)]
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

    def _evaluate(self, source: Any) -> Any:
        frame = _ExpressionFrame()
        def screen():
            if frame.screen is None: frame.screen = self._screen()
            return frame.screen
        visual = {
            "matches": lambda template: bool(self._matches(screen(), str(template))),
            "count": lambda template: len(self._matches(screen(), str(template))),
            "scene_is": lambda scene: bool(self.context.scene_matcher and self.context.scene_matcher.scene_is(screen(), str(scene))),
        }
        return ExpressionEvaluator(self.context.variables, visual).evaluate(source)

    def _forbidden(self) -> list[PixelRegion]:
        output = list(self.task.forbidden_regions)
        for item in self.context.forbidden_regions:
            x1,y1,x2,y2 = item.pixels(self.task.width, self.task.height)
            output.append(PixelRegion(x1,y1,x2-x1,y2-y1))
        return output

    def _loop_for(self, name: str) -> _CandidateLoop | None:
        return next((loop for loop in reversed(self._candidate_loops) if loop.item_name==name),None)

    def _refresh_candidates(self, loop: _CandidateLoop, radius: int | None = None) -> None:
        screen=self._current_screen()
        candidates=self._matches(screen,loop.source[0].template_name)
        radius=loop.radius if radius is None else radius
        unused=set(range(len(candidates)))
        refreshed: dict[int,MatchResult]={}
        expected={index:loop.current.get(index,loop.source[index]).center for index in range(len(loop.source)) if index not in loop.processed}
        for index in range(len(loop.source)):
            if index in loop.processed:continue
            center=expected[index]
            choices=[i for i in unused if (candidates[i].center[0]-center[0])**2+(candidates[i].center[1]-center[1])**2<=radius**2]
            if not choices:continue
            chosen=min(choices,key=lambda i:((candidates[i].center[0]-center[0])**2+(candidates[i].center[1]-center[1])**2,-candidates[i].confidence,candidates[i].center))
            unused.remove(chosen);refreshed[index]=candidates[chosen]
        for index in expected:loop.current.pop(index,None)
        loop.current.update(refreshed)

    def _candidate(self, name: str, validation: str = "recheck", radius: int = 24) -> MatchResult:
        value=self.context.variables.get(name)
        if not isinstance(value,MatchResult):raise WorkflowError(f"候选变量 {name} 未包含匹配结果")
        if validation not in {"recheck", "relocalize", "none"}:
            raise WorkflowError(f"候选验证策略无效: {validation}")
        if validation == "none": return value
        if value.screen_revision == self.context.screen_revision and self.context.last_screen is not None:
            return value
        if value.source == "ocr":
            return self._candidate_ocr(name, value, validation, radius, self._loop_for(name))
        loop=self._loop_for(name)
        if validation == "relocalize":
            if loop is not None:
                self._refresh_candidates(loop,radius)
                value=loop.current.get(loop.active_index)
            else:
                screen=self._screen(); candidates=self._matches(screen,value.template_name)
                choices=[item for item in candidates if (item.center[0]-value.center[0])**2+(item.center[1]-value.center[1])**2<=radius**2]
                value=min(choices,key=lambda item:((item.center[0]-value.center[0])**2+(item.center[1]-value.center[1])**2,-item.confidence,item.center)) if choices else None
            if value is None:
                message=f"候选 {name} 在中心半径 {radius} 像素内未重新定位"
                if loop is None: raise WorkflowError(message)
                raise _CandidateMissing(message)
        else:
            threshold=self.task.templates[value.template_name].threshold
            screen=self._screen()
            matches=self._matches(screen,value.template_name,self._match_region(value))
            value=matches[0] if matches else None
            if value is None:
                message=f"候选 {name} 原位置信度低于来源模板阈值 {threshold:.3f}"
                if loop is None: raise WorkflowError(message)
                raise _CandidateMissing(message)
        self.context.variables.set(name,value)
        if self.context.event_sink and loop is not None and validation=="relocalize":self.context.event_sink.publish("candidate-relocalized",node_id=loop.node_id,index=loop.active_index,total=len(loop.source),bounds=value.bounds,confidence=value.confidence)
        return value

    @staticmethod
    def _match_region(value: MatchResult) -> PixelRegion:
        x1,y1,x2,y2=value.bounds
        return PixelRegion(x1,y1,x2-x1,y2-y1)

    def _load_ocr_recipe(self, recipe_id: str):
        if not hasattr(self, "_recipe_cache"): self._recipe_cache = {}
        if recipe_id not in self._recipe_cache:
            from .loader import TaskDefinitionLoader
            recipe = TaskDefinitionLoader().load_file(self.task.root/"ocr"/f"{recipe_id}.yaml")
            steps = recipe.workflows["main"].steps
            self._recipe_cache[recipe_id] = (
                next((s for s in steps if s.type=="ocr"), None),
                next((s for s in steps if s.type=="regex"), None),
            )
        return self._recipe_cache[recipe_id]

    def _ocr_screen(self, recipe_ocr) -> np.ndarray:
        pre = recipe_ocr.data.get("preprocess") or {}
        if (pre.get("color_filter") or {}).get("enabled"): return self._lossless_screen()
        return self._screen()

    def _clipped_region(self, x1, y1, x2, y2) -> PixelRegion:
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(self.task.width, x2), min(self.task.height, y2)
        if x2 <= x1 or y2 <= y1: raise WorkflowError("OCR 复核区域为空")
        return PixelRegion(x1, y1, x2-x1, y2-y1)

    def _ocr_matches_in_region(self, screen, recipe_id: str, region):
        recipe_ocr, recipe_regex = self._load_ocr_recipe(recipe_id)
        if recipe_ocr is None or recipe_regex is None:
            raise WorkflowError(f"OCR 配方 {recipe_id} 必须包含 OCR 与 Regex 节点")
        pre = recipe_ocr.data.get("preprocess") or {}
        min_confidence = float(recipe_ocr.data.get("minimum_confidence", .8))
        pattern = str(recipe_regex.data.get("pattern", ""))
        pairs = []
        for box in self.context.ocr_service.detect_boxes(screen, region, pre, min_confidence):
            m = re.search(pattern, box.text)
            if not m: continue
            x1,y1,x2,y2 = box.bounds
            mr = MatchResult(recipe_id, box.confidence, ((x1+x2)//2,(y1+y2)//2),
                             box.bounds, "ocr", self.context.screen_revision, source="ocr")
            pairs.append((mr, m))
        return pairs

    def _candidate_ocr(self, name, value, validation, radius, loop):
        recipe_id = value.template_name
        recipe_ocr, _ = self._load_ocr_recipe(recipe_id)
        cx, cy = value.center
        if validation == "relocalize":
            region = self._clipped_region(cx-radius, cy-radius, cx+radius, cy+radius)
            message = f"候选 {name} 在中心半径 {radius} 像素内未重新定位到匹配文字"
        else:
            x1,y1,x2,y2 = value.bounds
            region = self._clipped_region(x1-OCR_RECHECK_MARGIN, y1-OCR_RECHECK_MARGIN,
                                          x2+OCR_RECHECK_MARGIN, y2+OCR_RECHECK_MARGIN)
            message = f"候选 {name} 原位置未再识别出匹配文字"
        screen = self._ocr_screen(recipe_ocr)
        pairs = self._ocr_matches_in_region(screen, recipe_id, region)
        candidates = [mr for mr,_ in pairs]
        new = min(candidates, key=lambda mr:(mr.center[0]-cx)**2+(mr.center[1]-cy)**2) if candidates else None
        if new is None:
            if loop is None: raise WorkflowError(message)
            raise _CandidateMissing(message)
        self.context.variables.set(name, new)
        if self.context.event_sink and loop is not None and validation=="relocalize":
            self.context.event_sink.publish("candidate-relocalized", node_id=loop.node_id,
                index=loop.active_index, total=len(loop.source), bounds=new.bounds, confidence=new.confidence)
        return new

    def _point(self, node: NodeDefinition) -> ScreenPoint:
        self._last_target_match=self._last_ocr_target=None
        target = node.data.get("target") or {}
        if "variable" in target:
            name=str(target["variable"])
            point = self.context.variables.get(name)
            if isinstance(point,MatchResult):
                match=self._candidate(name,str(node.data.get("candidate_validation","recheck")),int(node.data.get("candidate_relocalize_radius_pixels",24)));self._last_target_match=match
                return ScreenPoint(*match.center,self.context.screen_revision)
            if not isinstance(point, ScreenPoint): raise WorkflowError(f"节点 {node.id} 目标变量不是 point")
            if point.screen_revision!=self.context.screen_revision and name in self._visual_producers:
                self._execute_node(self._visual_producers[name],0)
                point=self.context.variables.get(name)
            if point.screen_revision != self.context.screen_revision: raise WorkflowError(f"节点 {node.id} 坐标已过期")
            return point
        if "ocr" in target:
            from .loader import TaskDefinitionLoader
            recipe_id=str(target["ocr"]);recipe=TaskDefinitionLoader().load_file(self.task.root/"ocr"/f"{recipe_id}.yaml")
            steps=recipe.workflows["main"].steps
            ocr=next((item for item in steps if item.type=="ocr"),None)
            regex=next((item for item in steps if item.type=="regex"),None)
            if ocr is None or ocr.data.get("region") is None:raise WorkflowError(f"OCR 配方 {recipe_id} 没有固定识别区域")
            condition=str(node.data.get("condition","accepted and matched"))
            if not node.data.get("recheck_ocr",True):
                recipe_outputs={str(ocr.data.get(key,"")) for key in ("output","confidence_output","accepted_output")}
                if regex:
                    recipe_outputs.add(str(regex.data.get("matched_output","")))
                    recipe_outputs.update(str(spec.get("output","")) for spec in (regex.data.get("groups") or {}).values())
                referenced=ExpressionEvaluator.variable_names(condition);required={str(ocr.data.get("accepted_output",""))}|(referenced&recipe_outputs)
                missing=sorted(required-self._executed_ocr_outputs)
                if missing:raise WorkflowError(f"OCR 配方 {recipe_id} 尚未在当前工作流调用中执行完成；缺少输出: {', '.join(missing)}。请开启点击前重新 OCR，或将该配方的 OCR/Regex 节点放到 Click 之前")
                passed=bool(self._evaluate(condition));values={name:self.context.variables.get(name) for name in sorted(referenced&recipe_outputs)}
                self._last_ocr_target={"recipe":recipe_id,"cached":True,"condition":condition,"passed":passed,"values":values}
                if self.context.event_sink:self.context.event_sink.publish("ocr-click-check",node_id=node.id,**self._last_ocr_target)
                if not passed:raise WorkflowError(f"OCR 已有结果点击条件不成立: values={values!r}, condition={condition!r}")
                region=ocr.data["region"]
                return ScreenPoint(region.x+region.width//2,region.y+region.height//2,self.context.screen_revision)
            if self.context.ocr_service is None:raise WorkflowError("未配置 OCR 服务")
            ocr_pre=ocr.data.get("preprocess") or {}
            need_lossless=bool(((ocr_pre.get("color_filter") or {}).get("enabled")))
            ocr_screen=self._lossless_screen() if need_lossless else self._screen()
            result=self.context.ocr_service.recognize(ocr_screen,ocr.data["region"],ocr_pre)
            accepted=result.confidence>=float(ocr.data.get("minimum_confidence",.8))
            matched=bool(regex and re.search(str(regex.data["pattern"]),result.text))
            definitions={name:VariableDefinition(name,ValueType.BOOLEAN,value) for name,value in {"accepted":accepted,"matched":matched}.items()}
            passed=ExpressionEvaluator(VariableStore(definitions)).evaluate(condition)
            self._last_ocr_target={"recipe":recipe_id,"text":result.text,"confidence":result.confidence,"accepted":accepted,"matched":matched,"condition":condition,"passed":passed}
            if self.context.event_sink:self.context.event_sink.publish("ocr-click-check",node_id=node.id,**self._last_ocr_target)
            if not passed:raise WorkflowError(f"OCR 点击条件不成立: text={result.text!r}, confidence={result.confidence:.3f}, accepted={accepted}, matched={matched}, condition={condition!r}")
            region=ocr.data["region"]
            return ScreenPoint(region.x+region.width//2,region.y+region.height//2,self.context.screen_revision)
        template_id = str(target.get("template", ""))
        screen = self._screen(); matches = self._matches(screen, template_id)
        selection = target.get("selection") or {}; matches = self._sort(matches, str(selection.get("order", "confidence-desc")))
        index = int(selection.get("index", 0))
        if index < 0 or index >= len(matches): raise WorkflowError(f"节点 {node.id} 匹配索引越界: {index}/{len(matches)}")
        self._last_target_match=matches[index]
        return ScreenPoint(*matches[index].center, self.context.screen_revision)

    def _action_allowed(self) -> None:
        self._checkpoint()

    def _action_gate(self, node_id: str, action_kind: str):
        """单次动作前门禁（spec 007 C3）。无门禁回调时维持旧行为（仅抢占检查点），返回 None；否则返回 ActionGateResult。"""
        callback=getattr(self.context,'interrupt_action_gate',None)
        if callback is None:
            self.context.preemption.checkpoint(defer_scheduled=self.context.popup_active)
            return None
        return callback(self,node_id=node_id,action_kind=action_kind)

    def _gate_until_allowed(self, node_id: str, action_kind: str) -> None:
        """固定坐标动作（input-text / swipe 追加动作）：门禁处理弹窗直至放行；持续被中断则 fail-closed。"""
        for _ in range(ACTION_GATE_MAX_ATTEMPTS+1):
            result=self._action_gate(node_id,action_kind)
            if result is None or result.allowed:return
        raise WorkflowError(f"节点 {node_id} 动作前门禁多次被弹窗中断，已停止")

    def _execute_node(self, node: NodeDefinition, loop_depth: int) -> None:
        self._checkpoint(); kind = node.type
        if kind == "noop": return
        if kind == "set":
            value = self._evaluate(node.data.get("value")); self.context.variables.set(str(node.data["variable"]), value); return
        if kind == "sleep": self._sleep(float(node.data.get("seconds", 0))); return
        if kind == "assert":
            value = self._evaluate(node.data.get("condition"))
            if not value: raise WorkflowError(str(node.data.get("message", f"断言失败: {node.id}")))
            return
        if kind == "if":
            value = self._evaluate(node.data.get("condition"))
            if self.context.event_sink:
                for skipped in node.children["else" if value else "then"]:self.context.event_sink.publish("node-skipped",node_id=skipped.id)
            self._execute_nodes(node.children["then" if value else "else"], loop_depth); return
        if kind == "while":
            started = self._now(); maximum = int(node.data["max_iterations"]); duration = float(node.data["max_duration_seconds"])
            for iteration in range(maximum):
                if self.context.event_sink:self.context.event_sink.publish("loop-progress",node_id=node.id,iteration=iteration+1,max_iterations=maximum,remaining_seconds=max(0,duration-(self._now()-started)))
                if self._now()-started >= duration: break
                if "condition" in node.data:
                    value = self._evaluate(node.data["condition"])
                    if not value: return
                try: self._execute_nodes(node.children["body"], loop_depth + 1)
                except _Continue: continue
                except _Break: return
            raise WorkflowError(f"循环 {node.id} 达到安全上限")
        if kind == "for-each-match":
            items=self.context.variables.get(str(node.data["items"]))
            if not isinstance(items,(list,tuple)):raise WorkflowError(f"节点 {node.id}.items 未产生 match-list")
            if len(items)>int(node.data["max_iterations"]):raise WorkflowError(f"循环 {node.id} 候选数超过安全上限")
            loop=_CandidateLoop(node.id,str(node.data["item"]),tuple(items),int(node.data.get("relocalize_radius_pixels",24)),str(node.data.get("on_missing","fail")),{},set())
            started=self._now();self._candidate_loops.append(loop)
            try:
                for index,original in enumerate(loop.source):
                    if self._now()-started>=float(node.data["max_duration_seconds"]):raise WorkflowError(f"循环 {node.id} 达到安全上限")
                    loop.active_index=index
                    self.context.variables.set(str(node.data["item"]),loop.current.get(index,original))
                    # The loop's historical behavior is local re-localization; body consumers may opt into another strategy.
                    try:current=self._candidate(loop.item_name,"relocalize",loop.radius)
                    except _CandidateMissing as exc:
                        if loop.on_missing=="skip":
                            if self.context.event_sink:self.context.event_sink.publish("candidate-skipped",node_id=node.id,index=index,total=len(loop.source),message=str(exc))
                            loop.processed.add(index);continue
                        raise
                    self.context.variables.set(str(node.data["item"]),current);self.context.variables.set(str(node.data["index"]),index)
                    if self.context.event_sink:self.context.event_sink.publish("candidate-progress",node_id=node.id,index=index,total=len(loop.source),bounds=current.bounds,confidence=current.confidence,relocalized=current is not original)
                    try:self._execute_nodes(node.children["body"],loop_depth+1)
                    except _Continue:pass
                    except _Break:return
                    except _CandidateMissing as exc:
                        if loop.on_missing!="skip":raise
                        if self.context.event_sink:self.context.event_sink.publish("candidate-skipped",node_id=node.id,index=index,total=len(loop.source),message=str(exc))
                    finally:loop.processed.add(index)
            finally:self._candidate_loops.pop()
            return
        if kind == "break": raise _Break()
        if kind == "continue": raise _Continue()
        if kind == "call-workflow":
            document_kind=node.data.get('document_kind','task')
            target=(self.context.workflow_library.resolve(node.data['task']) if document_kind=='task' else self.context.workflow_library.resolve(node.data['task'],document_kind)) if node.data.get('task') else self.task
            name=str(node.data['workflow'])
            inputs={k:self._evaluate(v) for k,v in (node.data.get('inputs') or {}).items()}
            values=self.invoke(target,name,inputs)
            for key,variable in (node.data.get('outputs') or {}).items():self.context.variables.set(variable,values[key])
            return
        if kind == "ocr":
            if self.context.ocr_service is None: raise WorkflowError("未配置 OCR 服务")
            ocr_preprocess = node.data.get("preprocess") or {}
            needs_lossless = bool(((ocr_preprocess.get("color_filter") or {})
                                   .get("enabled")))
            raw_region=node.data.get("region")
            if isinstance(raw_region,dict) and "match" in raw_region:
                match=self._candidate(str(raw_region["match"]),str(node.data.get("candidate_validation","recheck")),int(node.data.get("candidate_relocalize_radius_pixels",24)));screen=self._lossless_screen() if needs_lossless else self._current_screen();ocr_region=self._match_region(match)
            else:screen=self._lossless_screen() if needs_lossless else self._screen();ocr_region=raw_region
            result = self.context.ocr_service.recognize(screen, ocr_region, ocr_preprocess)
            if self.context.event_sink:
                self.context.event_sink.publish("ocr", node_id=node.id, text=result.text, confidence=result.confidence)
            self.context.variables.set(str(node.data["output"]), result.text)
            self.context.variables.set(str(node.data["confidence_output"]), float(result.confidence))
            self.context.variables.set(str(node.data["accepted_output"]), result.confidence >= float(node.data.get("minimum_confidence", .8)))
            self._executed_ocr_outputs.update(str(node.data[key]) for key in ("output","confidence_output","accepted_output"))
            return
        if kind == "regex":
            pattern=node.data.get("pattern")
            if not isinstance(pattern,str) or not pattern.strip():raise WorkflowError(f"节点 {node.id} 正则不能为空")
            source = self._evaluate(node.data.get("input")); match = re.search(pattern, str(source))
            self.context.variables.set(str(node.data["matched_output"]), match is not None)
            for group, spec in (node.data.get("groups") or {}).items():
                spec = spec or {}; value = match.group(group) if match is not None else None
                if value is None:
                    if "default" not in spec: raise WorkflowError(f"节点 {node.id} 捕获组 {group} 无值且没有 default")
                    value = str(spec["default"])
                self.context.variables.set(str(spec["output"]), str(value))
            self._executed_ocr_outputs.add(str(node.data["matched_output"]));self._executed_ocr_outputs.update(str(spec["output"]) for spec in (node.data.get("groups") or {}).values())
            retry=node.data.get("retry")
            if retry:
                passed=self._evaluate(retry["until"])
                if type(passed) is not bool:raise WorkflowError(f"节点 {node.id}.retry.until 必须返回 boolean")
                attempt=self._retry_attempts.get(node.id,0)
                if not passed and self._retry(node,attempt,f"停止条件未满足: {retry['until']}"):
                    previous=self._previous_node
                    if previous is None or previous.type!="ocr":raise WorkflowError(f"节点 {node.id} 联合重试缺少紧邻 OCR")
                    self.context.invalidate_visual_state();self._execute_node(previous,0)
                    self._retry_attempts[node.id]=attempt+1
                    try:return self._execute_node(node,0)
                    finally:self._retry_attempts.pop(node.id,None)
            return
        if kind == "match":
            target = node.data.get("target") or {}; within=(target.get("within") or {}).get("match")
            if within:
                match=self._candidate(str(within),str(node.data.get("candidate_validation","recheck")),int(node.data.get("candidate_relocalize_radius_pixels",24)));screen=self._current_screen();matches=self._matches(screen,str(target.get("template")),self._match_region(match))
            else:screen = self._screen();matches=self._matches(screen, str(target.get("template")))
            matches = self._sort(matches, str((target.get("selection") or {}).get("order", "confidence-desc")))
            name = str(node.data["output"]); definition = self.context.variables.definitions[name]
            index=int((target.get("selection") or {}).get("index",0))
            retry=node.data.get("retry");ready=(bool(matches) if definition.type==ValueType.MATCH_LIST else index<len(matches))
            attempt=self._retry_attempts.get(node.id,0)
            if not ready and retry and self._retry(node,attempt,f"当前候选数 {len(matches)}，需要索引 {index}"):
                self.context.invalidate_visual_state();self._retry_attempts[node.id]=attempt+1
                try:return self._execute_node(node,loop_depth)
                finally:self._retry_attempts.pop(node.id,None)
            if definition.type==ValueType.MATCH_LIST:value=tuple(matches)
            elif not matches and index==0:value=None
            elif not 0<=index<len(matches):raise WorkflowError(f"节点 {node.id} 匹配索引越界: {index}/{len(matches)}")
            else:value=matches[index]
            self.context.variables.set(name,value)
            return
        if kind == "ocr-search":
            if self.context.ocr_service is None: raise WorkflowError("未配置 OCR 服务")
            from .loader import TaskDefinitionLoader
            recipe_id = str(node.data["recipe"])
            recipe_ocr, recipe_regex = self._load_ocr_recipe(recipe_id)
            if recipe_ocr is None or recipe_regex is None:
                raise WorkflowError(f"节点 {node.id} OCR 配方必须包含 OCR 与 Regex 节点")
            search_region = node.data.get("search_region")  # PixelRegion 或 None（全屏）
            screen = self._ocr_screen(recipe_ocr)
            pairs = self._ocr_matches_in_region(screen, recipe_id, search_region)
            selection = node.data.get("selection") or {}
            order = str(selection.get("order","confidence-desc"))
            index = int(selection.get("index",0))
            by_obj = {id(mr): m for mr,m in pairs}
            ordered = [(mr, by_obj[id(mr)]) for mr in self._sort([mr for mr,_ in pairs], order)]
            out_name = str(node.data["output"])
            vtype = self.context.variables.definitions[out_name].type
            ready = bool(ordered) if vtype==ValueType.MATCH_LIST else index < len(ordered)
            retry = node.data.get("retry")
            attempt = self._retry_attempts.get(node.id,0)
            if not ready and retry and self._retry(node, attempt, f"当前命中 {len(ordered)} 块，需要索引 {index}"):
                self.context.invalidate_visual_state(); self._retry_attempts[node.id]=attempt+1
                try: return self._execute_node(node, loop_depth)
                finally: self._retry_attempts.pop(node.id,None)
            if vtype==ValueType.MATCH_LIST: value = tuple(mr for mr,_ in ordered)
            elif not ordered and index==0: value=None
            elif not 0<=index<len(ordered): raise WorkflowError(f"节点 {node.id} 匹配索引越界: {index}/{len(ordered)}")
            else: value = ordered[index][0]
            self.context.variables.set(out_name, value)
            self.context.variables.set(str(node.data["matched_output"]), bool(ordered))
            selected = ordered[index] if index < len(ordered) else None
            for group, spec in (node.data.get("groups") or {}).items():
                spec = spec or {}
                group_value = selected[1].group(group) if selected else None
                if group_value is None:
                    if "default" not in spec: raise WorkflowError(f"节点 {node.id} 捕获组 {group} 无值且没有 default")
                    group_value = str(spec["default"])
                self.context.variables.set(str(spec["output"]), str(group_value))
            if self.context.event_sink:
                self.context.event_sink.publish("ocr-search", node_id=node.id, recipe=recipe_id,
                                                hits=[asdict(mr) for mr,_ in ordered])
            return
        if kind == "call":
            if self.context.extension_registry is None: raise WorkflowError("未配置视觉扩展注册表")
            screen = self._screen(); registration = self.context.extension_registry.get(self.task.id, str(node.data["function"]))
            inputs = {key: self._evaluate(value) for key, value in (node.data.get("inputs") or {}).items()}
            fn_context = VisionFunctionContext(screen, self.context.screen_revision, self.task.root, self.context.variables.snapshot(), self.context.failure_directory)
            result = self.context.extension_registry.call(self.task.id, str(node.data["function"]), fn_context, inputs)
            if not result.success: raise WorkflowError(result.message or f"视觉函数 {node.data['function']} 失败")
            for returned, variable in (node.data.get("outputs") or {}).items():
                if returned not in registration.outputs or returned not in result.outputs: raise WorkflowError(f"视觉函数缺少输出: {returned}")
                if self.context.variables.definitions[str(variable)].type.value != registration.outputs[returned]: raise WorkflowError(f"视觉函数输出类型不兼容: {returned}")
                self.context.variables.set(str(variable), result.outputs[returned])
                if isinstance(result.outputs[returned],ScreenPoint):self._visual_producers[str(variable)]=node
            return
        if kind == "click":
            self._action_allowed();attempt=0;gate_attempts=0;retry=node.data.get("retry") or {};success_condition=retry.get("success_condition")
            while True:
                try: point = self._point(node)
                except (_CandidateMissing,WorkflowError) as exc:
                    if not self._retry(node,attempt,str(exc)): raise
                    attempt+=1;self.context.invalidate_visual_state();continue
                if any(item.contains(Point(point.x, point.y)) for item in self._forbidden()): raise WorkflowError(f"点击 ({point.x},{point.y}) 位于禁区")
                if self.context.mode == RunMode.DRY_RUN: return
                if self.context.event_sink:
                    self.context.event_sink.publish("action-proposed",node_id=node.id,kind="click",point={"x":point.x,"y":point.y},forbidden=False,
                        template=asdict(self._last_target_match) if self._last_target_match else None,ocr=self._last_ocr_target,forbidden_regions=[asdict(r) for r in self._forbidden()])
                if self.context.mode == RunMode.CONFIRM and not self.context.confirm(f"任务 {self.task.id} 节点 {node.id} 点击 ({point.x},{point.y})，是否执行？[y/N] "): raise TaskCancelled("用户取消")
                if self.context.mode == RunMode.CONFIRM:
                    self._checkpoint();self.context.invalidate_visual_state();point = self._point(node)
                    if any(item.contains(Point(point.x, point.y)) for item in self._forbidden()): raise WorkflowError("重新定位的点击坐标位于禁区")
                gate=self._action_gate(node.id,'tap')
                if gate is not None and not gate.allowed:
                    gate_attempts+=1
                    if gate_attempts>ACTION_GATE_MAX_ATTEMPTS:raise WorkflowError(f"节点 {node.id} 动作前门禁多次被弹窗中断，已停止")
                    self.context.invalidate_visual_state();continue
                self.context.device.tap(point.x, point.y);self.context.invalidate_visual_state()
                if not success_condition:return
                self._sleep(float(retry["interval_seconds"]));self.context.invalidate_visual_state()
                passed=self._evaluate(success_condition)
                if type(passed) is not bool:raise WorkflowError(f"节点 {node.id}.retry.success_condition 必须返回 boolean")
                if passed:return
                reason=f"点击后验收条件未满足: {success_condition}"
                if not self._retry(node,attempt,reason,wait=False):raise WorkflowError(f"节点 {node.id} 点击后验收失败: {success_condition}")
                attempt+=1
        if kind == "input-text":
            from ..device import validate_input_text
            self._action_allowed();value=self._evaluate(node.data["value"])
            clear=node.data.get("clear_existing",True);submit=str(node.data.get("submit","none"))
            try:validate_input_text(value,submit)
            except ValueError as exc:raise WorkflowError(str(exc)) from exc
            if self.context.mode == RunMode.DRY_RUN:return
            if self.context.event_sink:self.context.event_sink.publish("action-proposed",node_id=node.id,kind="input-text",text=value,length=len(value),clear_existing=clear,submit=submit)
            if self.context.mode == RunMode.CONFIRM and not self.context.confirm(f"任务 {self.task.id} 节点 {node.id} 输入 {value!r}，是否执行？[y/N] "):raise TaskCancelled("用户取消")
            self._gate_until_allowed(node.id,'input-text')
            self.context.device.input_text(value,clear,submit);self.context.invalidate_visual_state();return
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
            self._gate_until_allowed(node.id,'swipe')
            self.context.device.swipe(start.x,start.y,end.x,end.y,int(node.data.get("duration_ms",500))); self.context.invalidate_visual_state()
            if node.data.get('tap_at_end') or release:
                self._gate_until_allowed(node.id,'tap' if (node.data.get('tap_at_end') and not release) else 'swipe')
                if release:
                    self.context.device.swipe(end.x,end.y,release['x'],release['y'],node.data.get('release_duration_ms',500))
                elif hold:
                    self.context.device.swipe(end.x,end.y,end.x,end.y,hold)
                else:
                    self.context.device.tap(end.x,end.y)
                self.context.invalidate_visual_state()
            return
        if kind == "wait-until":
            deadline = self._now()+float(node.data.get("timeout_seconds",10)); interval=float(node.data.get("poll_interval_seconds",.5))
            interrupt_time=self.context.interrupt_seconds
            iteration=0
            while True:
                iteration+=1
                if self.context.event_sink:self.context.event_sink.publish("wait-progress",node_id=node.id,iteration=iteration,remaining_seconds=max(0,deadline-self._now()))
                value = self._evaluate(node.data.get("condition"))
                if value:
                    return
                if self._now() >= deadline:break
                self._sleep(min(interval,max(0,deadline-self._now())))
                deadline+=self.context.interrupt_seconds-interrupt_time
                interrupt_time=self.context.interrupt_seconds
            raise WorkflowError(f"节点 {node.id} 等待条件超时")
        if kind == "return":
            value = node.data.get("value") or {}; status = str(value.get("status", "success"))
            retry = self._evaluate(value["retry_after_seconds"]) if "retry_after_seconds" in value else None
            raise _Returned(WorkflowReturn(status, float(retry) if retry is not None else None, str(value.get("message", "")),{k:self._evaluate(v) for k,v in (value.get('outputs') or {}).items()}))
        if kind == "fail": raise WorkflowError(str(node.data.get("message", f"节点 {node.id} 主动失败")))
        raise WorkflowError(f"未实现节点类型: {kind}")

    def _execute_nodes(self, nodes: tuple[NodeDefinition, ...], loop_depth: int = 0) -> None:
        for node in nodes:
            self._steps.append({"id": node.id, "type": node.type,**self.context.frame})
            controller = self.context.debug_controller
            if controller and controller.before_node(node.id, node.type, self.context.variables.snapshot()):
                self.context.invalidate_visual_state()
            try:
                self._previous_node=getattr(self,"_current_node",None);self._current_node=node
                self._execute_node(node, loop_depth)
            except (_Returned, _Break, _Continue):
                if controller: controller.after_node(node.id, node.type, self.context.variables.snapshot())
                raise
            except _SkipTask:
                raise
            except Exception as exc:
                origin=getattr(exc,"_shengshu_origin_node_id",node.id)
                setattr(exc,"_shengshu_origin_node_id",origin)
                if self.context.event_sink and not getattr(exc,"_shengshu_failure_published",False):
                    setattr(exc,"_shengshu_failure_published",True)
                    self.context.event_sink.publish("node-failed", node_id=origin, message=str(exc))
                strategy=str(node.data.get("on_error", "fail"))
                business=isinstance(exc,(WorkflowError,ExpressionError,VariableError,OcrError))
                if not business or self.context.automation_blocked or isinstance(exc, (DeviceError, TaskCancelled, PreemptionRequested, TaskDeadlineExceeded, VisionError)) or strategy == "fail":
                    raise
                if strategy == "skip-task":
                    if self.context.event_sink:self.context.event_sink.publish("node-error-handled",origin_node_id=origin,boundary_node_id=node.id,strategy=strategy,message=str(exc))
                    raise _SkipTask(str(exc)) from exc
                if strategy == "skip-node":
                    if self.context.event_sink:
                        self.context.event_sink.publish("node-error-handled",origin_node_id=origin,boundary_node_id=node.id,strategy=strategy,message=str(exc))
                        self.context.event_sink.publish("node-skipped",node_id=node.id,message=str(exc),on_error=strategy)
                    continue
                raise WorkflowError(f"节点 {node.id}.on_error 无效: {strategy}") from exc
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
        saved=self._task,self.context.variables,self._visual_producers,self._executed_ocr_outputs,self._current_node,self._previous_node
        self._task=task;self.context.variables=VariableStore(definitions);self._visual_producers={};self._executed_ocr_outputs=set()
        try:
            for key,value in values.items():self.context.variables.set(key,value)
            try:self._call_workflow(name);returned=WorkflowReturn('success')
            except _Returned as exc:returned=exc.value
            if returned.status not in {'success','completed'}:raise WorkflowError(returned.message or f'子工作流返回 {returned.status}')
            outputs=(signature or {}).get('outputs',{})
            if set(returned.outputs)!=set(outputs):raise WorkflowError('子工作流返回字段与声明不一致')
            return {k:scalar(returned.outputs[k],v['type'],k) for k,v in outputs.items()}
        finally:
            self._task,self.context.variables,self._visual_producers,self._executed_ocr_outputs,self._current_node,self._previous_node=saved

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
        self._candidate_loops=[]
        self._executed_ocr_outputs=set()
        context.variables = VariableStore(workflow_variables(task.variables,workflow,task.workflows[workflow].interface),variable_values,on_variable_set); context.screen_revision = 0; context.last_screen = None
        for key,value in injected.items():context.variables.set(key,value)
        try:
            signature=task.workflows[workflow].interface or {}
            arguments=main_arguments(task,inputs) if workflow=='main' and function_inputs is None else bind_inputs(signature.get('inputs',{}),function_inputs or {})
            for key,value in arguments.items():context.variables.set(key,value)
            self._call_workflow(workflow)
            returned = WorkflowReturn("success")
        except _Returned as exc: returned = exc.value
        except TaskCancelled as exc:return TaskResult(TaskStatus.CANCELLED,str(exc),workflow,len(self._steps),tuple(self._steps))
        except PreemptionRequested as exc:
            status=TaskStatus.CANCELLED if exc.reason=='workbench-stop' else TaskStatus.PREEMPTED
            return TaskResult(status,str(exc),workflow,len(self._steps),tuple(self._steps))
        except TaskDeadlineExceeded as exc:return TaskResult(TaskStatus.TIMEOUT,str(exc),workflow,len(self._steps),tuple(self._steps))
        except _SkipTask as exc:return TaskResult(TaskStatus.SKIPPED,str(exc),workflow,len(self._steps),tuple(self._steps))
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
        return TaskResult(status, returned.message or returned.status, workflow, len(self._steps), tuple(self._steps), returned.retry_after_seconds, outputs=returned.outputs)

