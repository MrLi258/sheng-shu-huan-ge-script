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

# 耗时分布保留的最近样本上限
_LATENCY_SAMPLES = 200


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
