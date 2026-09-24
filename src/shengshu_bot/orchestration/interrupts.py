from __future__ import annotations

import ast
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml

from ..geometry import NormalizedRegion, PixelRegion, Point
from ..vision import MatchResult, TemplateSpec, VisionEngine, load_pixel_probe


class InterruptValidationError(ValueError):
    pass


@dataclass(frozen=True)
class PopupDefinition:
    id: str
    priority: int
    task: str
    workflow: str
    detection: TemplateSpec
    poll_interval_seconds: float = 0.5
    stable_hits: int = 2
    cooldown_seconds: float = 1.0
    timeout_seconds: float = 60.0
    max_depth: int = 8
    chain_timeout_seconds: float = 180.0
    anchors: tuple[object, ...] = ()
    anchor_mode: str = 'all'
    handler: object | None = None
    # 加载期派生：任一锚点是 OCR 元组即为 True；fast 检测通道整体跳过此类弹窗
    uses_ocr: bool = False
    # 加载期派生：与 anchors 一一对应；模板锚点为多点比色探针（OCR 锚点为 None）
    template_probes: tuple[object, ...] = ()
    # 加载期派生：与 anchors 一一对应的归一化区域（模板锚点取 spec.region，OCR 锚点取配方 region）
    anchor_regions: tuple[NormalizedRegion, ...] = ()
    # 该弹窗可能同类堆叠多个（如积压红包）：一次处理工作流只消一个、露出下一个属正常，
    # 处理后同 id 仍在场应继续处理而非判"假成功"；安全由实例上限 + chain_timeout 兜底
    stackable: bool = False
    # 任务作用域局域弹窗（task.yaml expected_popups）：
    #  scope='task' 时仅在所属任务执行窗口期存在于检测合集（任务结束即 pop）；
    #  passive=True 时不主动抢占入队，正常路径由任务节点自行处理，仅在弹窗链终检扫描时被排空
    scope: str = 'global'
    passive: bool = False


def load_interrupts(root: Path, overrides=None) -> dict[str, PopupDefinition]:
    output: dict[str, PopupDefinition] = {}
    if not root.exists() and not overrides:
        return output
    overrides=overrides or {}
    for manifest in sorted(set(root.glob("*/interrupt.yaml"))|set(overrides)):
        if not manifest.resolve().is_relative_to(root.resolve()):raise InterruptValidationError('弹窗目录越界')
        raw = overrides[manifest] if manifest in overrides else yaml.safe_load(manifest.read_text(encoding="utf-8")) or {}
        popup_id = str(raw.get("id", ""))
        if raw.get("schema_version") != 2 or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", popup_id):
            raise InterruptValidationError(f"弹窗定义无效: {manifest}")
        if 'task' in raw or 'detection' in raw:continue
        if popup_id in output:raise InterruptValidationError(f"重复弹窗 ID: {popup_id}")
        workflow=raw.get('workflow')
        if not workflow:continue
        if not re.fullmatch(r'[a-z0-9][a-z0-9-]*',str(workflow)):raise InterruptValidationError(f'弹窗 {popup_id} 处理工作流无效')
        if not 0<float(raw.get("poll_interval_seconds",.5))<=3600:raise InterruptValidationError("弹窗轮询间隔无效")
        mode=str(raw.get('anchor_mode','all')).lower()
        if mode not in {'all','any'}:raise InterruptValidationError('弹窗 anchor_mode 必须为 all 或 any')
        anchors=[];template_probes=[];anchor_regions=[]
        for index,item in enumerate(raw.get('anchors') or []):
            if isinstance(item,dict) and item.get('ocr'):
                recipe_id=str(item['ocr']); recipe_path=manifest.parent/'ocr'/f'{recipe_id}.yaml'
                if not recipe_path.is_file(): raise InterruptValidationError(f'弹窗 {popup_id} OCR 配方不存在: {recipe_id}')
                from ..workflow import TaskDefinitionLoader
                recipe=TaskDefinitionLoader().load_file(recipe_path); steps=recipe.workflows.get('main').steps if recipe.workflows.get('main') else ()
                ocr=next((x for x in steps if x.type=='ocr'),None); regex=next((x for x in steps if x.type=='regex'),None)
                if not ocr or not regex or not ocr.data.get('region'): raise InterruptValidationError(f'弹窗 {popup_id} OCR 配方必须包含固定区域 OCR 和 Regex')
                condition=str(item.get('condition','accepted and matched'))
                if not set(condition.replace('and',' ').replace('or',' ').replace('not',' ').split()) <= {'accepted','matched'}: raise InterruptValidationError(f'弹窗 {popup_id} OCR 锚点条件无效')
                anchors.append((ocr,regex,condition))
                template_probes.append(None)
                ocr_region=ocr.data['region']
                anchor_regions.append(NormalizedRegion(ocr_region.x/720,ocr_region.y/1280,(ocr_region.x+ocr_region.width)/720,(ocr_region.y+ocr_region.height)/1280))
                continue
            file=(manifest.parent/str(item.get('file',''))).resolve()
            if not file.is_relative_to(manifest.parent.resolve()) or not file.is_file():raise InterruptValidationError(f'弹窗检测素材不存在或越界: {file}')
            threshold=float(item.get('threshold',.9))
            if not 0<threshold<=1:raise InterruptValidationError('弹窗锚点阈值无效')
            region_raw=item.get('region');region=NormalizedRegion(0,0,1,1)
            if region_raw:
                pixel=PixelRegion(int(region_raw['x']),int(region_raw['y']),int(region_raw['width']),int(region_raw['height']));pixel.validate(720,1280)
                region=NormalizedRegion(pixel.x/720,pixel.y/1280,(pixel.x+pixel.width)/720,(pixel.y+pixel.height)/1280)
            anchors.append(TemplateSpec(f'{popup_id}:{index}',file,popup_id,region,threshold))
            template_probes.append(load_pixel_probe(file))
            anchor_regions.append(region)
        if not anchors:continue
        workflow_path=manifest.parent/'workflows.yaml'
        if not workflow_path.is_file() or not workflow_path.resolve().is_relative_to(manifest.parent.resolve()):raise InterruptValidationError('弹窗处理工作流文档不存在或越界')
        from ..workflow import TaskDefinitionLoader
        handler=TaskDefinitionLoader().load_file(workflow_path)
        if workflow not in handler.workflows:raise InterruptValidationError(f'弹窗处理工作流不存在: {workflow}')
        stable=raw.get('stable_hits',2);depth=raw.get('max_depth',8)
        if type(stable) is not int or not 1<=stable<=100 or type(depth) is not int or not 1<=depth<=16:raise InterruptValidationError('弹窗稳定次数/嵌套深度无效')
        stackable=raw.get('stackable',False)
        if type(stackable) is not bool:raise InterruptValidationError('弹窗 stackable 必须为布尔值')
        limits=[raw.get('cooldown_seconds',1),raw.get('timeout_seconds',60),raw.get('chain_timeout_seconds',180)]
        if any(type(v) not in (float,int) or not math.isfinite(v) or v<0 for v in limits) or limits[1]<=0 or limits[2]<=0:raise InterruptValidationError('弹窗时间上限无效')
        spec=anchors[0]
        uses_ocr=any(isinstance(anchor,tuple) for anchor in anchors)
        output[popup_id] = PopupDefinition(
            popup_id,int(raw.get('priority',1000)),handler.id,str(workflow),spec,float(raw.get('poll_interval_seconds',.5)),stable,*limits[:2],depth,limits[2],tuple(anchors),mode,handler,uses_ocr,tuple(template_probes),tuple(anchor_regions),stackable,
        )
    return output


@dataclass
class DetectionStats:
    """检测流水线计数（data-model §8）。idle/region 跳过只在后台帧差门控路径累计。

    注：recognizer 被 monitor 线程与工作线程共享，计数器为近似观测值（GIL 下 += 基本原子），
    正式的周期聚合与事件在 US6 处理；熔断跳过 circuit_skipped 在 US4 接入。
    """
    rounds: int = 0
    idle_skips: int = 0
    region_skips: int = 0
    probe_rejects: int = 0
    template_matches: int = 0
    ocr_runs: int = 0
    circuit_skipped: int = 0
    detected_total: int = 0


# --- US4：单弹窗识别健康状态（data-model §7）---
HEALTH_FAILURE_THRESHOLD = 5      # 连续失败多少次后熔断
HEALTH_COOLDOWN_SECONDS = 30.0    # 熔断后冷却多久进入 half-open 试探
HEALTH_MAX_ERROR_LEN = 300        # last_error 最大长度，防止异常消息灌入


@dataclass
class PopupHealth:
    """单个弹窗的识别健康状态。state 取 healthy / failing / circuit_open。"""
    state: str = "healthy"
    consecutive_failures: int = 0
    total_failures: int = 0
    last_error: str | None = None
    last_failed_at: float | None = None
    circuit_opened_at: float | None = None

    def should_attempt(self, now: float) -> bool:
        if self.state != "circuit_open":
            return True
        # 冷却到期则放行一次（隐式 half-open）
        return self.circuit_opened_at is not None and now - self.circuit_opened_at >= HEALTH_COOLDOWN_SECONDS

    def record_failure(self, now: float, error: str):
        events = []
        self.consecutive_failures += 1
        self.total_failures += 1
        self.last_error, self.last_failed_at = error, now
        if self.state == "circuit_open":
            # half-open 试探再次失败：重新计冷却，不重复发 popup-circuit-open
            self.circuit_opened_at = now
            return events
        if self.consecutive_failures >= HEALTH_FAILURE_THRESHOLD:
            self.state = "circuit_open"
            self.circuit_opened_at = now
            events.append("popup-circuit-open")
        else:
            self.state = "failing"
            events.append("popup-detect-error")
        return events

    def record_success(self):
        if self.state == "healthy":
            self.consecutive_failures = 0
            return None
        self.state = "healthy"
        self.consecutive_failures = 0
        self.circuit_opened_at = None
        return "popup-recovered"


# --- US4：OCR 锚点条件白名单布尔求值（替换 eval，T031）---
_CONDITION_NAMES = {"accepted", "matched"}
_CONDITION_ALLOWED = (ast.Expression, ast.BoolOp, ast.UnaryOp, ast.Name, ast.Load,
                      ast.And, ast.Or, ast.Not)


def validate_anchor_condition(condition: str) -> bool:
    """加载期校验：只允许 accepted/matched 与 and/or/not/括号。"""
    try:
        tree = ast.parse(condition, mode="eval")
    except SyntaxError:
        return False
    for node in ast.walk(tree):
        if not isinstance(node, _CONDITION_ALLOWED):
            return False
        if isinstance(node, ast.Name) and node.id not in _CONDITION_NAMES:
            return False
    return True


def evaluate_anchor_condition(condition: str, values: dict) -> bool:
    tree = ast.parse(condition, mode="eval")

    def _eval(node):
        if isinstance(node, ast.BoolOp):
            results = [_eval(v) for v in node.values]
            return all(results) if isinstance(node.op, ast.And) else any(results)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not _eval(node.operand)
        if isinstance(node, ast.Name) and node.id in _CONDITION_NAMES:
            return bool(values.get(node.id, False))
        raise ValueError("OCR 锚点条件只允许 accepted/matched 与 and/or/not/括号")

    return bool(_eval(tree.body))


class PopupRecognizer:
    def __init__(self, vision: VisionEngine, *, clock=time.monotonic, event_sink=None):
        self.vision = vision
        self.ocr_service = None
        self.stats = DetectionStats()
        self.clock = clock
        self.event_sink = event_sink
        self.health: dict[str, PopupHealth] = {}

    def _health_for(self, popup_id: str) -> PopupHealth:
        health = self.health.get(popup_id)
        if health is None:
            health = PopupHealth()
            self.health[popup_id] = health
        return health

    def _emit(self, name: str, **payload) -> None:
        if self.event_sink is not None:
            self.event_sink.publish(name, **payload)

    @staticmethod
    def _safe_error(exc: Exception) -> str:
        # 只保留可打印文本并截断，绝不把图像字节 / 凭据写进 last_error
        text = "".join(c if c.isprintable() else "?" for c in str(exc))[:HEALTH_MAX_ERROR_LEN]
        return text or exc.__class__.__name__

    def _guarded_evaluate(self, screen, definition, *, allow_ocr, frame_revision, now):
        """评估单个弹窗并接健康状态：识别抛错只记该弹窗故障、不外抛；本轮无异常则记健康。"""
        try:
            match = self._evaluate_popup(
                screen, definition, allow_ocr=allow_ocr, frame_revision=frame_revision)
        except Exception as exc:
            health = self._health_for(definition.id)
            for event in health.record_failure(now, self._safe_error(exc)):
                self._emit(event, popup_id=definition.id, error=health.last_error,
                           consecutive_failures=health.consecutive_failures,
                           total_failures=health.total_failures)
            return None
        health = self._health_for(definition.id)
        event = health.record_success()
        if event is not None:
            self._emit(event, popup_id=definition.id)
        return match

    @property
    def probe_rejects(self) -> int:
        # 向后兼容（benchmark 等直接读取该属性）
        return self.stats.probe_rejects

    def detect(self, screen: np.ndarray, definitions: dict[str, PopupDefinition], enabled, *, mode: str = "full", frame_revision: int = -1, differ=None) -> list[tuple[PopupDefinition, MatchResult]]:
        """单帧检测，返回命中弹窗列表（工作线程复核/扫描/fast 门禁使用，不做候选维持）。"""
        found, _skipped = self.detect_tracks(
            screen, definitions, enabled, mode=mode, frame_revision=frame_revision,
            differ=differ, sustain_ids=())
        return found

    def detect_tracks(self, screen: np.ndarray, definitions: dict[str, PopupDefinition], enabled, *, mode: str = "full", frame_revision: int = -1, differ=None, sustain_ids=()) -> tuple[list[tuple[PopupDefinition, MatchResult]], list[str]]:
        """分级检测流水线（spec 007 US3 / data-model §4-§6、契约 C2），返回 (命中, 门控跳过)。

        - differ 仅由后台 monitor 线程传入：先 update，全局静止则不寻找新弹窗；非静止再按弹窗
          锚点 region 做分区帧差，区域未变的弹窗整组跳过。工作线程的复核/扫描与 fast 门禁
          不传 differ（事件驱动检测必须出结果，且 FrameDiffer 不跨线程共享，见 data-model §11）。
        - fast 通道（动作前门禁）只跑模板锚点：整体跳过 uses_ocr 弹窗且绝不触达 ocr_service。
        - 每个弹窗内部：探针（代表色粗筛）→ matchTemplate（缓存）→ OCR（仅排前的锚点放行后）。
        - sustain_ids（仅后台 monitor）：已命中但尚未凑齐 stable_hits 的候选。弹窗是静态 UI，
          弹出后画面静止，若静止帧一律返回空，observe 会清空命中计数导致 stable_hits 永远凑不齐。
          因此静止/区域未变时，对候选做廉价"在场维持"：有模板 gate 只跑模板（零 OCR），
          纯 OCR 弹窗兜底跑 OCR；其余弹窗计入 skipped（observe 对 skipped 保持计数不清零）。
          维持未命中也计入 skipped（保守保持），最终由变化帧完整检测与动作前 fresh 复核裁决。
        """
        if mode not in ("full", "fast"):
            raise ValueError(f"未知检测模式: {mode}")
        self.stats.rounds += 1
        sustain = set(sustain_ids or ())
        found: list[tuple[PopupDefinition, MatchResult]] = []
        skipped: list[str] = []
        frame_diff = None

        def sustain_allow_ocr(definition) -> bool:
            # 有模板 gate 则只跑模板（零 OCR）；纯 OCR 弹窗才兜底 OCR
            anchors = definition.anchors or (definition.detection,)
            return not any(not isinstance(anchor, tuple) for anchor in anchors)

        if mode == "full" and differ is not None:
            frame_diff = differ.update(screen)
            now = self.clock()
            if frame_diff.is_idle:
                self.stats.idle_skips += 1
                # 全局静止：不寻找新弹窗；候选做在场维持；曾故障且 half-open 到期者给一次试探
                for popup_id in enabled:
                    definition = definitions.get(popup_id)
                    if definition is None:
                        continue
                    if popup_id in sustain:
                        match = self._guarded_evaluate(
                            screen, definition, allow_ocr=sustain_allow_ocr(definition),
                            frame_revision=frame_revision, now=now)
                        if match is not None:
                            found.append((definition, match))
                        continue
                    health = self._health_for(popup_id)
                    if health.state != "healthy" and health.should_attempt(now):
                        match = self._guarded_evaluate(
                            screen, definition, allow_ocr=sustain_allow_ocr(definition),
                            frame_revision=frame_revision, now=now)
                        if match is not None:
                            found.append((definition, match))
                        continue
                    skipped.append(popup_id)
                return self._finalize(found), skipped
        for popup_id in enabled:
            definition = definitions.get(popup_id)
            now = self.clock()
            # fast 通道（动作前门禁）：只跑模板锚点，整体跳过 OCR 弹窗且绝不触达 ocr_service
            if definition and mode == "fast" and definition.uses_ocr:
                continue
            if not definition:
                continue
            # 熔断只作用于后台 full 轮询；fast 门禁无条件看画面（不被熔断致盲，硬契约）
            if mode == "full":
                health = self._health_for(popup_id)
                if not health.should_attempt(now):
                    self.stats.circuit_skipped += 1
                    skipped.append(popup_id)
                    continue
            # 分区帧差（仅后台门控）：锚点区域都未变化则整组跳过；候选做在场维持
            if frame_diff is not None and definition.anchor_regions:
                if not any(frame_diff.region_changed(region) for region in definition.anchor_regions):
                    if popup_id in sustain:
                        match = self._guarded_evaluate(
                            screen, definition, allow_ocr=sustain_allow_ocr(definition),
                            frame_revision=frame_revision, now=now)
                        if match is not None:
                            found.append((definition, match))
                        continue
                    self.stats.region_skips += 1
                    skipped.append(popup_id)
                    continue
            match = self._guarded_evaluate(
                screen, definition, allow_ocr=(mode == "full"),
                frame_revision=frame_revision, now=now)
            if match is not None:
                found.append((definition, match))
        return self._finalize(found), skipped

    def _finalize(self, found):
        self.stats.detected_total += len(found)
        return sorted(found, key=lambda item: -item[0].priority)

    def _evaluate_popup(self, screen: np.ndarray, definition: PopupDefinition, *, allow_ocr: bool, frame_revision: int):
        """评估单个弹窗；allow_ocr=False 时只评估模板锚点（fast 门禁 / 静止维持）。"""
        anchors = definition.anchors or (definition.detection,)
        matches = []
        # 廉价锚点优先评估：模板（探针+matchTemplate）在前、OCR 锚点最后。
        # 这样无弹窗时模板探针即短路、绝不触达 OCR，与 yaml 中锚点的书写顺序无关
        # （工作台 UI 常把 OCR 锚点排在前，二级化收益不能依赖手工调序）。
        ordered_anchors = sorted(enumerate(anchors), key=lambda item: isinstance(item[1], tuple))
        for index, anchor in ordered_anchors:
            if isinstance(anchor, tuple):
                if not allow_ocr:
                    continue
                ocr, regex, condition = anchor
                try:
                    if self.ocr_service is None:
                        raise RuntimeError
                    self.stats.ocr_runs += 1
                    result = self.ocr_service.recognize(screen, ocr.data['region'], ocr.data.get('preprocess') or {})
                    values = {'accepted': result.confidence >= float(ocr.data.get('minimum_confidence', .8)), 'matched': bool(re.search(str(regex.data.get('pattern', '')), result.text))}
                    if not evaluate_anchor_condition(condition, values):
                        continue
                    region = ocr.data['region']
                    bounds = (region.x, region.y, region.x + region.width, region.y + region.height)
                    matches.append(MatchResult(f'{definition.id}:ocr', result.confidence, (region.x + region.width // 2, region.y + region.height // 2), bounds, definition.id))
                    continue
                except Exception as exc:
                    from ..vision import VisionError
                    raise VisionError(f'Popup {definition.id} OCR 检测失败: {exc}') from exc
            # 多点比色粗筛：代表色缺失即明确不在场，跳过 matchTemplate（all 短路、any 跳过该锚点）
            probe = definition.template_probes[index] if index < len(definition.template_probes) else None
            gate_region = definition.anchor_regions[index] if index < len(definition.anchor_regions) else anchor.region
            if probe is not None and not probe.passes(screen, gate_region.pixels(screen.shape[1], screen.shape[0])):
                self.stats.probe_rejects += 1
                if definition.anchor_mode == 'all':
                    return None
                continue
            self.stats.template_matches += 1
            match = self.vision.match(screen, anchor, screen_revision=frame_revision)
            if match:
                matches.append(match)
            elif definition.anchor_mode == 'all':
                return None
        if not matches:
            return None
        if definition.anchor_mode == 'any':
            return max(matches, key=lambda item: item.confidence)
        # all：allow_ocr=False 时只要求参与评估的模板锚点全部命中（OCR 锚点已在变化沿确认身份）
        required = sum(1 for anchor in anchors if allow_ocr or not isinstance(anchor, tuple))
        if len(matches) == required:
            return min(matches, key=lambda item: item.confidence)
        return None
