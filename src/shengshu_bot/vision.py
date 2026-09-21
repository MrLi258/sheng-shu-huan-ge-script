from __future__ import annotations

import threading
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
    # Runtime fills this after a screenshot is captured.  Keeping the vision
    # result independent of TaskContext lets the engine remain reusable.
    screen_revision: int = -1


class VisionError(RuntimeError): pass


class VisionEngine:
    def __init__(self, expected_size: tuple[int, int] = (720, 1280)):
        self.expected_size = expected_size
        # 绝对路径 -> (mtime, 模板数组)；模板在一次运行内不变，按 mtime 失效以支持热替换
        self._template_cache: dict[str, tuple[float, np.ndarray]] = {}
        self._cache_lock = threading.RLock()

    def validate_screen(self, screen: np.ndarray) -> None:
        height, width = screen.shape[:2]
        if (width, height) != self.expected_size:
            raise VisionError(f"Expected {self.expected_size[0]}x{self.expected_size[1]}, got {width}x{height}")

    def _load_template(self, file: Path) -> np.ndarray:
        """读模板图像并缓存；文件 mtime 变化后自动重读。返回数组只读使用。"""
        key = str(Path(file).resolve())
        try:
            mtime = Path(file).stat().st_mtime
        except OSError:
            mtime = None
        with self._cache_lock:
            cached = self._template_cache.get(key)
            if cached is not None and mtime is not None and cached[0] == mtime:
                return cached[1]
        template = cv2.imread(str(file), cv2.IMREAD_COLOR)
        if template is None:
            raise VisionError(f"Cannot read template: {file}")
        if mtime is not None:
            with self._cache_lock:
                self._template_cache[key] = (mtime, template)
        return template

    def invalidate_template_cache(self, file: Path | None = None) -> None:
        """热更素材后调用；file=None 清空全部，否则只清单个路径。"""
        with self._cache_lock:
            if file is None:
                self._template_cache.clear()
            else:
                self._template_cache.pop(str(Path(file).resolve()), None)

    def match(self, screen: np.ndarray, spec: TemplateSpec, *, screen_revision: int = -1) -> MatchResult | None:
        self.validate_screen(screen)
        template = self._load_template(spec.file)
        matches, _ = self._find_all_arrays(screen, template, spec.region.pixels(*screen.shape[1::-1]), spec.threshold, 0.3, spec, screen_revision)
        return matches[0] if matches else None

    def find_all_arrays(self, screen: np.ndarray, template: np.ndarray, region: tuple[int, int, int, int], threshold: float, *, iou_threshold: float = .3, name: str = "capture") -> tuple[list[MatchResult], float | None]:
        self.validate_screen(screen)
        return self._find_all_arrays(screen, template, region, threshold, iou_threshold, TemplateSpec(name, Path(), name, threshold=threshold))

    def best_confidence_arrays(self, screen: np.ndarray, template: np.ndarray, region: tuple[int, int, int, int]) -> float:
        """Return the best score without materializing every below-threshold candidate."""
        self.validate_screen(screen)
        x1, y1, x2, y2 = region
        search = screen[y1:y2, x1:x2]
        th, tw = template.shape[:2]
        if th > search.shape[0] or tw > search.shape[1]:
            raise VisionError("Template is larger than its search region")
        scores = 1.0 - cv2.matchTemplate(search, template, cv2.TM_SQDIFF_NORMED)
        return float(cv2.minMaxLoc(scores)[1])

    def _find_all_arrays(self, screen: np.ndarray, template: np.ndarray, region: tuple[int, int, int, int], threshold: float, iou_threshold: float, spec: TemplateSpec, screen_revision: int = -1) -> tuple[list[MatchResult], float | None]:
        x1, y1, x2, y2 = region
        search = screen[y1:y2, x1:x2]
        th, tw = template.shape[:2]
        if th > search.shape[0] or tw > search.shape[1]:
            raise VisionError(f"Template {spec.name} is larger than its search region")
        scores = 1.0 - cv2.matchTemplate(search, template, cv2.TM_SQDIFF_NORMED)
        _, best_score, _, _ = cv2.minMaxLoc(scores)
        ys, xs = np.where(scores >= threshold)
        candidates = [MatchResult(spec.name, float(scores[y, x]), (x1 + x + tw // 2 + spec.click_offset[0], y1 + y + th // 2 + spec.click_offset[1]), (x1 + x, y1 + y, x1 + x + tw, y1 + y + th), spec.state, screen_revision) for y, x in zip(ys.tolist(), xs.tolist())]
        candidates.sort(key=lambda item: -item.confidence)
        kept: list[MatchResult] = []
        def iou(a, b):
            ax1, ay1, ax2, ay2 = a; bx1, by1, bx2, by2 = b
            area = max(0, min(ax2, bx2) - max(ax1, bx1)) * max(0, min(ay2, by2) - max(ay1, by1))
            union = (ax2-ax1)*(ay2-ay1) + (bx2-bx1)*(by2-by1) - area
            return area / union if union else 0
        for item in candidates:
            if all(iou(item.bounds, old.bounds) <= iou_threshold for old in kept): kept.append(item)
        return kept, float(best_score)

    def find_all(self, screen: np.ndarray, spec: TemplateSpec, *, iou_threshold: float = .3,
                 region: tuple[int, int, int, int] | None = None, screen_revision: int = -1) -> list[MatchResult]:
        self.validate_screen(screen)
        template = self._load_template(spec.file)
        search_region = region or spec.region.pixels(screen.shape[1], screen.shape[0])
        return self._find_all_arrays(screen, template, search_region, spec.threshold, iou_threshold, spec, screen_revision)[0]

    def best_confidence(self, screen: np.ndarray, spec: TemplateSpec,
                        region: tuple[int, int, int, int] | None = None) -> float:
        self.validate_screen(screen)
        template = self._load_template(spec.file)
        search_region = region or spec.region.pixels(screen.shape[1], screen.shape[0])
        return self.best_confidence_arrays(screen, template, search_region)
