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
    # 结果来源：template（像素模板匹配）/ ocr（OCR 找字命中块）。
    # 点击前复核据此分流——模板走像素复核，OCR 块走「重新 OCR + 正则」复核。
    source: str = "template"


class VisionError(RuntimeError): pass


# 多点比色探针默认容差（BGR 每通道绝对差均 ≤ 该值记该点命中）
PROBE_DEFAULT_TOLERANCE = 18
# 探针只在局部搜索区生效：超过该像素数的大区域（典型为未指定 region 的全屏锚点）
# 颜色几乎必然存在、粗筛无收益且成本高，直接放行到 matchTemplate（安全方向，不漏检）
PROBE_MAX_REGION_PIXELS = 60_000
# 探针取样稳健性（smelt 漏检根治）：代表色只选"邻域成簇"的稳定结构色，
# 剔除仅 1~2 像素的孤立杂色（易随文案/抗锯齿变化消失而误杀）。
PROBE_NEIGHBOR_RADIUS = 1        # 取样邻域半径 1 → 3×3
PROBE_COLOR_CLUSTER_DELTA = 25   # 邻域像素与取样点每通道差 ≤25 计为同簇
PROBE_MIN_CLUSTER_SIZE = 3       # 邻域内同簇像素 ≥3 才算稳定结构色
PROBE_MIN_STABLE_POINTS = 4      # 成簇点 ≥4 才只用稳定点；否则回退固定选点（无结构模板）
PROBE_TARGET_POINTS = 6          # 稳定分支目标取样点数
PROBE_MAX_POINTS = 8
# passes 判定保守化：代表色命中比例 ≥ 该值即放行，个别点轻微变化不误杀（宁放行 matchTemplate）
PROBE_MIN_MATCH_RATIO = 0.6


class PixelProbe:
    """多点比色粗筛（按键精灵"多点比色"思路）：模板加载期派生 K 个代表色，运行期向量化判定。

    粗筛只回答"这些代表色是否都还在搜索区内"，不定位、不替代 matchTemplate：
    - 任一代表色在搜索区内完全缺失 -> 明确不在场，跳过昂贵的 matchTemplate（安全方向）；
    - 全部存在 -> 放行到 matchTemplate 精定位（可能误放，绝不漏检）。
    points 为 (dx, dy, bgr, tolerance)，dx/dy 是相对模板左上角的取样位置（保留几何信息）。
    points 为空表示不门控（极小模板），passes 恒 True。
    """

    def __init__(self, points: tuple, tolerance: int = PROBE_DEFAULT_TOLERANCE):
        self.tolerance = tolerance
        self.points = tuple(points)

    @property
    def disabled(self) -> bool:
        return not self.points

    def passes(self, screen: np.ndarray, region: tuple[int, int, int, int]) -> bool:
        """region 为 (x1, y1, x2, y2) 像素边界（与 NormalizedRegion.pixels 一致）。"""
        if not self.points:
            return True
        x1, y1, x2, y2 = region
        crop = screen[y1:y2, x1:x2]
        if crop.size == 0:
            return False
        if crop.shape[0] * crop.shape[1] > PROBE_MAX_REGION_PIXELS:
            # 大搜索区颜色杂、粗筛区分度低且成本高：放行 matchTemplate（零漏检风险）
            return True
        # 一次 C++ 遍历得到量化 3D 直方图（每通道 32 bin，bin 宽 8），再查每个代表色的
        # 容差邻域 bin 是否有像素；邻域按容差保守外扩，宁可多计也不漏判（粗筛安全方向）。
        bins = 32
        hist = cv2.calcHist([crop], [0, 1, 2], None, [bins, bins, bins], [0, 256, 0, 256, 0, 256])
        matched = 0
        for _dx, _dy, bgr, tolerance in self.points:
            span = []
            for channel, value in enumerate(bgr):
                low = max(0, int(np.floor((value - tolerance) / 256 * bins)))
                high = min(bins - 1, int(np.ceil((value + tolerance) / 256 * bins)))
                span.append(slice(low, high + 1))
            if hist[tuple(span)].sum() > 0:
                matched += 1
        # 保守判定：足够比例代表色在即放行；个别点缺失（轻微画面变化）不否决
        return matched / len(self.points) >= PROBE_MIN_MATCH_RATIO


def build_pixel_probe(template: np.ndarray, tolerance: int = PROBE_DEFAULT_TOLERANCE) -> PixelProbe:
    """从模板派生探针。

    代表色只取"邻域成簇"的稳定结构色（背景/色块），剔除孤立 1~2 像素杂色；
    与中心灰度差最大的特征点也限定在成簇点内。无成簇结构（随机噪声/纯细碎文字）
    时回退"四角+中心+全图差异点"，保证探针不退化、不轻易 disabled。
    """
    height, width = template.shape[:2]
    if height < 3 or width < 3:
        return PixelProbe((), tolerance)
    inset = 2 if min(height, width) >= 5 else 0
    fixed = [
        (inset, inset),
        (width - 1 - inset, inset),
        (inset, height - 1 - inset),
        (width - 1 - inset, height - 1 - inset),
        (width // 2, height // 2),
    ]
    gray = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY).astype(np.int16)
    center_gray = gray[height // 2, width // 2]

    def clustered(dx: int, dy: int) -> bool:
        x0 = max(0, dx - PROBE_NEIGHBOR_RADIUS)
        x1 = min(width, dx + PROBE_NEIGHBOR_RADIUS + 1)
        y0 = max(0, dy - PROBE_NEIGHBOR_RADIUS)
        y1 = min(height, dy + PROBE_NEIGHBOR_RADIUS + 1)
        patch = template[y0:y1, x0:x1][:, :, :3].astype(np.int16)
        close = (np.abs(patch - template[dy, dx][:3].astype(np.int16)) <= PROBE_COLOR_CLUSTER_DELTA).all(axis=2)
        return int(close.sum()) >= PROBE_MIN_CLUSTER_SIZE

    # 候选池：固定位置 + 稀疏网格（覆盖全图，便于找到成簇特征点）
    step = max(2, min(height, width) // 6)
    grid = [(x, y) for y in range(0, height, step) for x in range(0, width, step)]
    pool, pool_seen = [], set()
    for point in fixed + grid:
        if point in pool_seen:
            continue
        pool_seen.add(point)
        pool.append(point)
    stable = [point for point in pool if clustered(*point)]

    if len(stable) >= PROBE_MIN_STABLE_POINTS:
        stable_set = set(stable)
        chosen = [point for point in fixed if point in stable_set]
        # 替代旧"全图 argmax"：只在成簇点中取与中心灰度差最大者，排除孤立杂色
        feature = max(stable, key=lambda p: abs(int(gray[p[1], p[0]]) - int(center_gray)))
        if feature not in chosen:
            chosen.append(feature)
        for point in stable:
            if len(chosen) >= PROBE_TARGET_POINTS:
                break
            if point not in chosen:
                chosen.append(point)
        coords = chosen[:PROBE_MAX_POINTS]
    else:
        # 无成簇结构：回退固定点 + 全图差异最大点
        max_y, max_x = np.unravel_index(int(np.argmax(np.abs(gray - center_gray))), gray.shape)
        fallback = fixed + [(int(max_x), int(max_y))]
        coords, fb_seen = [], set()
        for point in fallback:
            if point in fb_seen:
                continue
            fb_seen.add(point)
            coords.append(point)

    points, seen = [], set()
    for dx, dy in coords:
        dx = int(min(max(dx, 0), width - 1))
        dy = int(min(max(dy, 0), height - 1))
        if (dx, dy) in seen:
            continue
        seen.add((dx, dy))
        bgr = tuple(int(v) for v in template[dy, dx][:3])
        points.append((dx, dy, bgr, tolerance))
    return PixelProbe(tuple(points), tolerance)


def load_pixel_probe(file: Path, tolerance: int = PROBE_DEFAULT_TOLERANCE) -> PixelProbe:
    """从模板图文件构建探针；读图失败按 VisionError 报配置错误，不静默降级。"""
    image = cv2.imread(str(file), cv2.IMREAD_COLOR)
    if image is None:
        raise VisionError(f"Cannot build pixel probe from template: {file}")
    return build_pixel_probe(image, tolerance)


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
