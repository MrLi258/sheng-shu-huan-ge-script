"""共享帧源（spec 007 阶段一）。

工作线程与弹窗监测线程通过同一 FrameSource 获取"最新画面"，避免两条路径各自
截图、争抢设备锁。阶段二的常驻帧流（minicap/scrcpy）只需实现同一协议。

- latest(max_age)：帧龄不超过 max_age 时直接复用缓存帧（零设备调用），否则刷新。
- capture()：强制截取新帧，revision 单调递增。
- 截图耗时用真实 perf_counter 计量；帧龄/节拍用可注入的 clock（测试可控）。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Protocol

import numpy as np

from .device import AndroidDevice
from .geometry import NormalizedRegion

# 耗时分布保留的最近样本上限
_LATENCY_SAMPLES = 200

# ---- 静止帧差（spec 007 US3 / data-model §4）----
# 画面切成 12×20 网格（720×1280 下每格 60×64）
FRAME_DIFF_GRID_COLS = 12
FRAME_DIFF_GRID_ROWS = 20
# 单像素灰度差超过该值计为"变化像素"
FRAME_DIFF_CELL_GRAY_DELTA = 25
# 单格内变化像素占比超过该值，判该格发生变化
FRAME_DIFF_CELL_CHANGED_RATIO = 0.02
# 全局变化格占比低于该值，判整帧静止（is_idle=True，跳过整轮检测）
FRAME_DIFF_GLOBAL_IDLE_RATIO = 0.03

# BGR → 灰度（Rec. 601 luma）
_LUMA_WEIGHTS = np.array([0.114, 0.587, 0.299], dtype=np.float32)


@dataclass(frozen=True)
class FrameSnapshot:
    """某一时刻的画面快照。同一 revision 的 screen 内容必须相同，调用方不得写图像。"""
    screen: np.ndarray
    revision: int
    captured_at: float


@dataclass
class FrameSourceStats:
    captures: int = 0
    reuses: int = 0
    capture_ms_p50: float = 0.0
    capture_ms_p95: float = 0.0
    last_frame_age_ms: float = 0.0


class FrameSource(Protocol):
    """统一的最新画面入口（阶段二 StreamFrameSource 实现同一协议）。"""

    def latest(self, max_age: float | None = None) -> FrameSnapshot: ...

    def capture(self) -> FrameSnapshot: ...

    def stats(self) -> FrameSourceStats: ...


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = q * (len(sorted_values) - 1)
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    fraction = position - low
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * fraction


class OnDemandFrameSource:
    """按需截图 + 最近帧缓存的帧源（阶段一实现）。"""

    def __init__(self, device: AndroidDevice, clock: Callable[[], float] = time.monotonic):
        self._device = device
        self._clock = clock
        self._lock = threading.RLock()
        self._latest: FrameSnapshot | None = None
        self._revision = 0
        self._captures = 0
        self._reuses = 0
        self._latencies: list[float] = []

    def capture(self) -> FrameSnapshot:
        # 真实墙钟计量截图耗时，不受注入 clock 影响
        started = time.perf_counter()
        screen = self._device.screenshot()  # 失败时直接上抛，不产生半更新快照
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        with self._lock:
            self._revision += 1
            snapshot = FrameSnapshot(screen=screen, revision=self._revision,
                                     captured_at=self._clock())
            self._latest = snapshot
            self._captures += 1
            self._latencies.append(elapsed_ms)
            if len(self._latencies) > _LATENCY_SAMPLES:
                self._latencies = self._latencies[-_LATENCY_SAMPLES:]
            return snapshot

    def latest(self, max_age: float | None = None) -> FrameSnapshot:
        with self._lock:
            if self._latest is not None and (
                max_age is None or self._clock() - self._latest.captured_at <= max_age
            ):
                self._reuses += 1
                return self._latest
        return self.capture()

    def stats(self) -> FrameSourceStats:
        with self._lock:
            ordered = sorted(self._latencies)
            age_ms = (self._clock() - self._latest.captured_at) * 1000.0 if self._latest else 0.0
            return FrameSourceStats(
                captures=self._captures,
                reuses=self._reuses,
                capture_ms_p50=_percentile(ordered, 0.50),
                capture_ms_p95=_percentile(ordered, 0.95),
                last_frame_age_ms=age_ms,
            )


@dataclass(eq=False)
class FrameDiff:
    """两帧之间的网格级变化结果。changed_cells shape=(rows, cols)，首帧全 True。"""
    changed_cells: np.ndarray
    changed_ratio: float
    is_idle: bool
    cols: int
    rows: int
    cell_w: int
    cell_h: int
    width: int
    height: int

    def region_changed(self, region: NormalizedRegion) -> bool:
        """归一化区域覆盖到的格子里是否存在变化；全屏区域在任意变化时都为 True。"""
        x1, y1, x2, y2 = region.pixels(self.width, self.height)
        c0 = max(0, x1 // self.cell_w)
        c1 = min(self.cols, int(np.ceil(x2 / self.cell_w)))
        r0 = max(0, y1 // self.cell_h)
        r1 = min(self.rows, int(np.ceil(y2 / self.cell_h)))
        if c1 <= c0 or r1 <= r0:
            return False
        return bool(self.changed_cells[r0:r1, c0:c1].any())


class FrameDiffer:
    """降采样灰度网格帧差。只持有"上一帧网格"，由唯一的后台监测线程驱动（data-model §11）。

    判定分两级：
    - 单格：格内前后帧灰度差 >cell_gray_delta 的像素占比 >cell_changed_ratio → 该格变化；
    - 全局：变化格占比 <global_idle_ratio → is_idle（整轮弹窗检测可跳过）。
    首帧（或画面尺寸变化）一律非静止，避免启动漏检。
    """

    def __init__(
        self,
        cols: int = FRAME_DIFF_GRID_COLS,
        rows: int = FRAME_DIFF_GRID_ROWS,
        cell_gray_delta: int = FRAME_DIFF_CELL_GRAY_DELTA,
        cell_changed_ratio: float = FRAME_DIFF_CELL_CHANGED_RATIO,
        global_idle_ratio: float = FRAME_DIFF_GLOBAL_IDLE_RATIO,
    ):
        self.cols = cols
        self.rows = rows
        self.cell_gray_delta = cell_gray_delta
        self.cell_changed_ratio = cell_changed_ratio
        self.global_idle_ratio = global_idle_ratio
        # (width, height, grid)；grid shape=(rows, cell_h, cols, cell_w)
        self._prev: tuple[int, int, np.ndarray] | None = None

    def _grid(self, screen: np.ndarray) -> tuple[np.ndarray, int, int, int, int]:
        height, width = screen.shape[0], screen.shape[1]
        cell_w = max(1, width // self.cols)
        cell_h = max(1, height // self.rows)
        usable = screen[: cell_h * self.rows, : cell_w * self.cols]
        luma = usable.astype(np.float32, copy=False) @ _LUMA_WEIGHTS
        grid = luma.reshape(self.rows, cell_h, self.cols, cell_w)
        return grid, width, height, cell_w, cell_h

    def update(self, screen: np.ndarray) -> FrameDiff:
        grid, width, height, cell_w, cell_h = self._grid(screen)
        if self._prev is None or self._prev[0] != width or self._prev[1] != height or self._prev[2].shape != grid.shape:
            changed_cells = np.ones((self.rows, self.cols), dtype=bool)
            changed_ratio = 1.0
            is_idle = False
        else:
            delta = np.abs(grid - self._prev[2])
            changed_pixels = delta > self.cell_gray_delta
            cell_ratio = changed_pixels.mean(axis=(1, 3))  # (rows, cols)
            changed_cells = cell_ratio > self.cell_changed_ratio
            changed_ratio = float(changed_cells.mean())
            is_idle = changed_ratio < self.global_idle_ratio
        self._prev = (width, height, grid)
        return FrameDiff(changed_cells, changed_ratio, is_idle,
                         self.cols, self.rows, cell_w, cell_h, width, height)
