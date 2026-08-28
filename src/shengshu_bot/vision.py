from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np
import yaml

from .models import MatchResult, PageState, Region, TemplateSpec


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

    def recognize(self, screen: np.ndarray, specs: list[TemplateSpec]) -> MatchResult | None:
        matches = [match for spec in specs if (match := self.match(screen, spec)) is not None]
        return max(matches, key=lambda item: item.confidence, default=None)


def load_templates(directory: Path, default_threshold: float = 0.86) -> list[TemplateSpec]:
    specs = []
    if not directory.exists(): return specs
    for path in sorted(directory.glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        specs.append(TemplateSpec(
            name=data["name"], file=directory / data["file"], state=PageState(data["state"]),
            region=Region(*map(float, data.get("region", [0, 0, 1, 1]))),
            threshold=float(data.get("threshold", default_threshold)),
            click_offset=tuple(map(int, data.get("click_offset", [0, 0]))),
        ))
    return specs
