from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from .geometry import NormalizedRegion


@dataclass(frozen=True)
class TemplateSpec:
    name: str
    file: Path
    state: str
    region: NormalizedRegion = NormalizedRegion(0, 0, 1, 1)
    threshold: float = 0.86
    click_offset: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class MatchResult:
    template_name: str
    confidence: float
    center: tuple[int, int]
    bounds: tuple[int, int, int, int]
    state: str


class VisionError(RuntimeError): pass


class VisionEngine:
    def __init__(self, expected_size: tuple[int, int] = (720, 1280)):
        self.expected_size = expected_size

    def validate_screen(self, screen: np.ndarray) -> None:
        height, width = screen.shape[:2]
        if (width, height) != self.expected_size:
            raise VisionError(f"Expected {self.expected_size[0]}x{self.expected_size[1]}, got {width}x{height}")

    def match(self, screen: np.ndarray, spec: TemplateSpec) -> MatchResult | None:
        self.validate_screen(screen)
        template = cv2.imread(str(spec.file), cv2.IMREAD_COLOR)
        if template is None:
            raise VisionError(f"Cannot read template: {spec.file}")
        height, width = screen.shape[:2]
        x1, y1, x2, y2 = spec.region.pixels(width, height)
        search = screen[y1:y2, x1:x2]
        th, tw = template.shape[:2]
        if th > search.shape[0] or tw > search.shape[1]:
            raise VisionError(f"Template {spec.name} is larger than its search region")
        result = cv2.matchTemplate(search, template, cv2.TM_SQDIFF_NORMED)
        min_difference, _, location, _ = cv2.minMaxLoc(result)
        confidence = 1.0 - min_difference
        if confidence < spec.threshold:
            return None
        left, top = x1 + location[0], y1 + location[1]
        center = (left + tw // 2 + spec.click_offset[0], top + th // 2 + spec.click_offset[1])
        return MatchResult(spec.name, float(confidence), center, (left, top, left + tw, top + th), spec.state)

    def find_all(self, screen: np.ndarray, spec: TemplateSpec, *, iou_threshold: float = .3) -> list[MatchResult]:
        self.validate_screen(screen)
        template = cv2.imread(str(spec.file), cv2.IMREAD_COLOR)
        if template is None: raise VisionError(f"Cannot read template: {spec.file}")
        height, width = screen.shape[:2]; x1, y1, x2, y2 = spec.region.pixels(width, height)
        search = screen[y1:y2, x1:x2]; th, tw = template.shape[:2]
        if th > search.shape[0] or tw > search.shape[1]: raise VisionError(f"Template {spec.name} is larger than its search region")
        scores = 1.0 - cv2.matchTemplate(search, template, cv2.TM_SQDIFF_NORMED)
        ys, xs = np.where(scores >= spec.threshold)
        candidates = []
        for y, x in zip(ys.tolist(), xs.tolist()):
            left, top = x1 + x, y1 + y
            candidates.append(MatchResult(spec.name, float(scores[y, x]), (left + tw // 2 + spec.click_offset[0], top + th // 2 + spec.click_offset[1]), (left, top, left + tw, top + th), spec.state))
        candidates.sort(key=lambda item: -item.confidence); kept: list[MatchResult] = []
        def iou(a, b):
            ax1, ay1, ax2, ay2 = a; bx1, by1, bx2, by2 = b
            area = max(0, min(ax2, bx2) - max(ax1, bx1)) * max(0, min(ay2, by2) - max(ay1, by1))
            union = (ax2-ax1)*(ay2-ay1) + (bx2-bx1)*(by2-by1) - area
            return area / union if union else 0
        for item in candidates:
            if all(iou(item.bounds, old.bounds) <= iou_threshold for old in kept): kept.append(item)
        return kept
