"""帧源契约测试（spec 007 US5 / T034）。

验证 FrameSource 协议在两类实现上的等价性：
- OnDemandFrameSource（screencap，阶段一）
- FakeStreamFrameSource（常驻帧流的测试镜像；M2 的 StreamFrameSource 照此实现）

核心契约：
1. 帧流 latest() 读内存最新帧，零设备调用；capture() 等待"下一帧"而非返回当前帧。
2. 帧流断流/等待超时，capture() 自动降级 screencap 兜底（screencap 永久保留）。
3. 两帧源对同一组画面，PopupRecognizer 检出结果 100% 一致（含命中场景）。
"""
from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from shengshu_bot.device import DeviceError, FakeDevice
from shengshu_bot.frame import (
    FrameSnapshot,
    FrameSourceStats,
    OnDemandFrameSource,
)
from shengshu_bot.orchestration.interrupts import PopupRecognizer, load_interrupts
from shengshu_bot.vision import VisionEngine

WIDTH, HEIGHT = 720, 1280


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeStreamFrameSource:
    """常驻帧流的测试镜像：后台"接收"由 push_frame 模拟；读帧零设备调用。

    M2 实现真实 StreamFrameSource 时，行为（latest/capture/降级/重连）须与本类一致。
    """

    def __init__(self, clock, fallback=None, wait_timeout=0.1):
        self._lock = threading.Condition()
        self._latest: FrameSnapshot | None = None
        self._revision = 0
        self._clock = clock
        self._fallback = fallback
        self._wait_timeout = wait_timeout
        self._stream_up = True
        self.captures = 0
        self.reuses = 0
        self.fallback_count = 0
        self._latencies: list[float] = []

    # ---- 模拟后台接收线程 ----
    def push_frame(self, screen: np.ndarray) -> None:
        with self._lock:
            self._revision += 1
            self._latest = FrameSnapshot(screen.copy(), self._revision,
                                         self._clock())
            self._lock.notify_all()

    def disconnect(self) -> None:
        with self._lock:
            self._stream_up = False
            self._lock.notify_all()

    def reconnect(self) -> None:
        with self._lock:
            self._stream_up = True
            self._lock.notify_all()

    # ---- FrameSource 协议 ----
    def latest(self, max_age: float | None = None) -> FrameSnapshot:
        with self._lock:
            if self._latest is not None and (
                max_age is None
                or self._clock() - self._latest.captured_at <= max_age
            ):
                self.reuses += 1
                return self._latest
        return self.capture()

    def capture(self) -> FrameSnapshot:
        started = time.perf_counter()
        need_fallback = False
        with self._lock:
            base = self._revision
            if not self._stream_up:
                need_fallback = True
            else:
                self._lock.wait_for(
                    lambda: self._revision > base or not self._stream_up,
                    self._wait_timeout)
                if self._revision > base:
                    self.captures += 1
                    self._latencies.append(
                        (time.perf_counter() - started) * 1000.0)
                    return self._latest
                need_fallback = True
        if need_fallback:
            return self._fallback_capture()
        raise AssertionError("unreachable")  # pragma: no cover

    def _fallback_capture(self) -> FrameSnapshot:
        self.fallback_count += 1
        if self._fallback is None:
            raise DeviceError("帧流断且无 screencap 兜底")
        snap = self._fallback.capture()
        with self._lock:
            self._revision += 1
            wrapped = FrameSnapshot(snap.screen, self._revision, self._clock())
            self._latest = wrapped
            self.captures += 1
            return wrapped

    def stats(self) -> FrameSourceStats:
        with self._lock:
            age = ((self._clock() - self._latest.captured_at) * 1000.0
                   if self._latest else 0.0)
            ordered = sorted(self._latencies)
            from shengshu_bot.frame import _percentile
            return FrameSourceStats(
                captures=self.captures,
                reuses=self.reuses,
                capture_ms_p50=_percentile(ordered, 0.5),
                capture_ms_p95=_percentile(ordered, 0.95),
                last_frame_age_ms=age,
            )


def _blank(fill=(35, 35, 45)):
    return np.full((HEIGHT, WIDTH, 3), fill, dtype=np.uint8)


def _with_rank_rush():
    screen = _blank()
    anchor = __import__("cv2").imread(
        "assets/interrupts/rank-rush/anchors/rank-rush-popup.png")
    assert anchor is not None, "需要 rank-rush 锚点素材"
    x, y, w, h = 161, 266, 121, 36
    screen[y:y + h, x:x + w] = anchor
    return screen


# ---- 帧流读帧契约 ----

def test_stream_latest_returns_pushed_frame_without_device():
    clock = FakeClock()
    fallback_device = FakeDevice([_blank()])
    fallback = OnDemandFrameSource(fallback_device, clock=clock)
    stream = FakeStreamFrameSource(clock, fallback=fallback)
    screen = _blank((10, 20, 30))
    stream.push_frame(screen)
    snap = stream.latest(max_age=0.5)
    assert isinstance(snap, FrameSnapshot)
    assert snap.revision == 1
    assert np.array_equal(snap.screen, screen)
    # 读内存帧：兜底设备零调用
    assert fallback_device.actions == []
    assert stream.fallback_count == 0


def test_stream_capture_waits_for_next_frame_not_current():
    clock = FakeClock()
    stream = FakeStreamFrameSource(clock, fallback=None, wait_timeout=2.0)
    stream.push_frame(_blank())  # 第一帧
    assert stream.latest().revision == 1

    result: list[FrameSnapshot] = []

    def delayed_push():
        time.sleep(0.15)
        clock.advance(0.05)
        stream.push_frame(_blank((5, 5, 5)))

    thread = threading.Thread(target=delayed_push)
    thread.start()
    snap = stream.capture()  # 必须等到第二帧，不能返回 revision 1
    thread.join()
    assert snap.revision == 2
    assert stream.fallback_count == 0


def test_stream_capture_falls_back_when_stream_stalls():
    clock = FakeClock()
    fallback_device = FakeDevice([_blank((80, 80, 80))])
    fallback = OnDemandFrameSource(fallback_device, clock=clock)
    stream = FakeStreamFrameSource(clock, fallback=fallback, wait_timeout=0.05)
    stream.push_frame(_blank())  # 只有一帧，之后"断流"
    snap = stream.capture()      # 等不到下一帧 → screencap 兜底
    assert stream.fallback_count == 1
    assert np.array_equal(snap.screen, _blank((80, 80, 80)))
    # 兜底帧也纳入缓存、revision 单调
    assert snap.revision == 2


def test_stream_capture_falls_back_immediately_when_disconnected():
    clock = FakeClock()
    fallback_device = FakeDevice([_blank((1, 2, 3))])
    fallback = OnDemandFrameSource(fallback_device, clock=clock)
    stream = FakeStreamFrameSource(clock, fallback=fallback)
    stream.push_frame(_blank())
    stream.disconnect()
    snap = stream.capture()  # 断流立即兜底，不空等
    assert stream.fallback_count == 1
    assert np.array_equal(snap.screen, _blank((1, 2, 3)))


def test_stream_reconnect_resumes_frame_delivery():
    clock = FakeClock()
    fallback_device = FakeDevice([_blank()])
    fallback = OnDemandFrameSource(fallback_device, clock=clock)
    stream = FakeStreamFrameSource(clock, fallback=fallback, wait_timeout=0.05)
    stream.push_frame(_blank())
    stream.disconnect()
    assert stream.capture().revision == 2  # 兜底一次
    stream.reconnect()
    stream.push_frame(_blank((9, 9, 9)))
    snap = stream.capture() if False else stream.latest(max_age=1.0)
    # 重连后新帧直接可读，不再兜底
    assert np.array_equal(snap.screen, _blank((9, 9, 9)))
    assert stream.fallback_count == 1


# ---- 两帧源检出一致性（核心）----

def test_two_sources_same_frames_produce_identical_detection():
    # 帧序列：无弹窗 → rank-rush 弹出 → 关闭 → 再次弹出
    frames = [_blank(), _with_rank_rush(), _blank(), _with_rank_rush()]
    expected_hits = [False, True, False, True]

    definitions = load_interrupts(__import__("pathlib").Path("assets/interrupts"))
    vision = VisionEngine((WIDTH, HEIGHT))
    recognizer = PopupRecognizer(vision)
    enabled = tuple(definitions.keys())

    # 源 1：OnDemand（FakeDevice 逐帧截图）
    od_device = FakeDevice([f.copy() for f in frames])
    od = OnDemandFrameSource(od_device, clock=FakeClock())
    # 源 2：帧流（逐帧 push）
    stream = FakeStreamFrameSource(FakeClock(), wait_timeout=2.0)

    for index, frame in enumerate(frames):
        snap_od = od.capture()
        stream.push_frame(frame)
        snap_st = stream.latest(max_age=1.0)  # 消费刚到达的帧（monitor 节拍）

        # revision 对齐、画面像素 100% 一致
        assert snap_od.revision == snap_st.revision == index + 1
        assert np.array_equal(snap_od.screen, frame)
        assert np.array_equal(snap_st.screen, frame)
        assert np.array_equal(snap_od.screen, snap_st.screen)

        found_od = recognizer.detect(snap_od.screen, definitions, enabled,
                                     mode="fast")
        found_st = recognizer.detect(snap_st.screen, definitions, enabled,
                                     mode="fast")
        ids_od = [d.id for d, _m in found_od]
        ids_st = [d.id for d, _m in found_st]
        assert ids_od == ids_st
        assert ("rank-rush" in ids_od) is expected_hits[index], (
            f"帧 {index} 命中期望 {expected_hits[index]}，实际 {ids_od}")

    # 帧流全程零兜底（帧按时到达）
    assert stream.fallback_count == 0
