from __future__ import annotations

import re
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import yaml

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
    poll_interval_seconds: float = 1.0
    stable_hits: int = 2
    cooldown_seconds: float = 1.0
    timeout_seconds: float = 60.0
    max_depth: int = 8
    chain_timeout_seconds: float = 180.0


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
        detection = raw.get("detection") or {}
        file = (manifest.parent / str(detection.get("file", ""))).resolve()
        try:file.relative_to(manifest.parent.resolve())
        except ValueError as exc:raise InterruptValidationError("弹窗素材不能越出定义目录") from exc
        if popup_id in output:raise InterruptValidationError(f"重复弹窗 ID: {popup_id}")
        for field in ("task","workflow"):
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]*",str(raw.get(field,"main" if field=="workflow" else ""))):raise InterruptValidationError(f"弹窗 {field} 必须为合法 ID")
        if not 0<=float(detection.get("threshold",.9))<=1 or not 0<float(raw.get("poll_interval_seconds",1))<=3600:raise InterruptValidationError("弹窗阈值或轮询间隔无效")
        if not file.is_file():
            raise InterruptValidationError(f"弹窗检测素材不存在: {file}")
        region_raw = detection.get("region")
        region = NormalizedRegion(0, 0, 1, 1)
        if region_raw:
            pixel = PixelRegion(int(region_raw["x"]), int(region_raw["y"]), int(region_raw["width"]), int(region_raw["height"]))
            pixel.validate(720, 1280)
            region = NormalizedRegion(pixel.x / 720, pixel.y / 1280, (pixel.x + pixel.width) / 720, (pixel.y + pixel.height) / 1280)
        offset = detection.get("offset") or {}
        stable=raw.get('stable_hits',2);depth=raw.get('max_depth',8)
        if type(stable) is not int or not 1<=stable<=100 or type(depth) is not int or not 1<=depth<=16:raise InterruptValidationError('弹窗稳定次数/嵌套深度无效')
        limits=[raw.get('cooldown_seconds',1),raw.get('timeout_seconds',60),raw.get('chain_timeout_seconds',180)]
        if any(type(v) not in (float,int) or not math.isfinite(v) or v<0 for v in limits) or limits[1]<=0 or limits[2]<=0:raise InterruptValidationError('弹窗时间上限无效')
        spec = TemplateSpec(popup_id, file, popup_id, region, float(detection.get("threshold", .9)), (int(offset.get("x", 0)), int(offset.get("y", 0))))
        output[popup_id] = PopupDefinition(
            popup_id, int(raw.get("priority", 1000)), str(raw["task"]),
            str(raw.get("workflow", "main")), spec, float(raw.get("poll_interval_seconds", 1)),stable,*limits[:2],depth,limits[2],
        )
    return output


class PopupRecognizer:
    def __init__(self, vision: VisionEngine):
        self.vision = vision

    def detect(self, screen: np.ndarray, definitions: dict[str, PopupDefinition], enabled) -> list[tuple[PopupDefinition, MatchResult]]:
        found = []
        for popup_id in enabled:
            definition = definitions.get(popup_id)
            if definition:
                match = self.vision.match(screen, definition.detection)
                if match:
                    found.append((definition, match))
        return sorted(found, key=lambda item: -item[0].priority)
