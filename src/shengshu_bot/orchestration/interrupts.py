from __future__ import annotations

import re
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml
import re

from ..geometry import NormalizedRegion, PixelRegion, Point
from ..vision import MatchResult, TemplateSpec, VisionEngine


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
        anchors=[]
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
                anchors.append((ocr,regex,condition)); continue
            file=(manifest.parent/str(item.get('file',''))).resolve()
            if not file.is_relative_to(manifest.parent.resolve()) or not file.is_file():raise InterruptValidationError(f'弹窗检测素材不存在或越界: {file}')
            threshold=float(item.get('threshold',.9))
            if not 0<threshold<=1:raise InterruptValidationError('弹窗锚点阈值无效')
            region_raw=item.get('region');region=NormalizedRegion(0,0,1,1)
            if region_raw:
                pixel=PixelRegion(int(region_raw['x']),int(region_raw['y']),int(region_raw['width']),int(region_raw['height']));pixel.validate(720,1280)
                region=NormalizedRegion(pixel.x/720,pixel.y/1280,(pixel.x+pixel.width)/720,(pixel.y+pixel.height)/1280)
            anchors.append(TemplateSpec(f'{popup_id}:{index}',file,popup_id,region,threshold))
        if not anchors:continue
        workflow_path=manifest.parent/'workflows.yaml'
        if not workflow_path.is_file() or not workflow_path.resolve().is_relative_to(manifest.parent.resolve()):raise InterruptValidationError('弹窗处理工作流文档不存在或越界')
        from ..workflow import TaskDefinitionLoader
        handler=TaskDefinitionLoader().load_file(workflow_path)
        if workflow not in handler.workflows:raise InterruptValidationError(f'弹窗处理工作流不存在: {workflow}')
        stable=raw.get('stable_hits',2);depth=raw.get('max_depth',8)
        if type(stable) is not int or not 1<=stable<=100 or type(depth) is not int or not 1<=depth<=16:raise InterruptValidationError('弹窗稳定次数/嵌套深度无效')
        limits=[raw.get('cooldown_seconds',1),raw.get('timeout_seconds',60),raw.get('chain_timeout_seconds',180)]
        if any(type(v) not in (float,int) or not math.isfinite(v) or v<0 for v in limits) or limits[1]<=0 or limits[2]<=0:raise InterruptValidationError('弹窗时间上限无效')
        spec=anchors[0]
        uses_ocr=any(isinstance(anchor,tuple) for anchor in anchors)
        output[popup_id] = PopupDefinition(
            popup_id,int(raw.get('priority',1000)),handler.id,str(workflow),spec,float(raw.get('poll_interval_seconds',.5)),stable,*limits[:2],depth,limits[2],tuple(anchors),mode,handler,uses_ocr,
        )
    return output


class PopupRecognizer:
    def __init__(self, vision: VisionEngine):
        self.vision = vision
        self.ocr_service = None

    def detect(self, screen: np.ndarray, definitions: dict[str, PopupDefinition], enabled, *, mode: str = "full", frame_revision: int = -1) -> list[tuple[PopupDefinition, MatchResult]]:
        if mode not in ("full", "fast"):
            raise ValueError(f"未知检测模式: {mode}")
        found = []
        for popup_id in enabled:
            definition = definitions.get(popup_id)
            # fast 通道（动作前门禁）：只跑模板锚点，整体跳过 OCR 弹窗且绝不触达 ocr_service
            if definition and mode == "fast" and definition.uses_ocr:
                continue
            if definition:
                matches=[]
                for anchor in definition.anchors or (definition.detection,):
                    if isinstance(anchor, tuple):
                        ocr,regex,condition=anchor
                        try:
                            if self.ocr_service is None: raise RuntimeError
                            result=self.ocr_service.recognize(screen,ocr.data['region'],ocr.data.get('preprocess') or {})
                            values={'accepted':result.confidence>=float(ocr.data.get('minimum_confidence',.8)),'matched':bool(re.search(str(regex.data.get('pattern','')),result.text))}
                            if not eval(condition,{'__builtins__':{}},values): continue
                            region=ocr.data['region']; bounds=(region.x,region.y,region.x+region.width,region.y+region.height)
                            matches.append(MatchResult(f'{definition.id}:ocr',result.confidence,(region.x+region.width//2,region.y+region.height//2),bounds,definition.id)); continue
                        except Exception as exc:
                            from ..vision import VisionError
                            raise VisionError(f'Popup {definition.id} OCR 检测失败: {exc}') from exc
                    match=self.vision.match(screen,anchor,screen_revision=frame_revision)
                    if match:matches.append(match)
                    elif definition.anchor_mode=='all':break
                if matches and (definition.anchor_mode=='any' or len(matches)==len(definition.anchors or (definition.detection,))):
                    found.append((definition,min(matches,key=lambda x:x.confidence) if definition.anchor_mode=='all' else max(matches,key=lambda x:x.confidence)))
        return sorted(found, key=lambda item: -item[0].priority)
