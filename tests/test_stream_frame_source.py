"""StreamFrameSource 降级与状态机单测（spec 007 US5 / M2）。

真实 minicap 连接/收帧由真机 smoke 与 M5 回归覆盖（协议同 M0 benchmark）；
本文件只验证：未启动/断连时 capture 走 screencap 兜底、revision 记账、错误上抛。
"""
from __future__ import annotations

import threading
import time

import numpy as np

from shengshu_bot.device import DeviceError, FakeDevice
from shengshu_bot.frame import (
    STREAM_STATE_HEALTHY,
    STREAM_STATE_RECONNECTING,
    STREAM_STATE_STARTING,
    FrameSnapshot,
    OnDemandFrameSource,
    StreamFrameSource,
)

WIDTH, HEIGHT = 720, 1280


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def blank(fill=(20, 20, 20)):
    return np.full((HEIGHT, WIDTH, 3), fill, dtype=np.uint8)


def make_source(fallback_fill=(70, 70, 70), *, started=False, **kwargs):
    device = FakeDevice([blank(fallback_fill)])
    fallback = OnDemandFrameSource(device, clock=FakeClock())
    source = StreamFrameSource(
        "adb", "emulator-test", WIDTH, HEIGHT,
        clock=FakeClock(), fallback=fallback, auto_deploy=False,
        wait_timeout=0.05, **kwargs)
    return source, fallback, device


def test_capture_before_start_uses_fallback():
    source, fallback, device = make_source((70, 70, 70))
    snap = source.capture()  # 状态 stopped → 立即兜底
    assert isinstance(snap, FrameSnapshot)
    assert np.array_equal(snap.screen, blank((70, 70, 70)))
    assert source.health().fallback_count == 1
    assert snap.revision == 1


def test_capture_without_fallback_raises():
    source = StreamFrameSource(
        "adb", "emulator-test", WIDTH, HEIGHT,
        clock=FakeClock(), fallback=None, auto_deploy=False)
    try:
        source.capture()
    except DeviceError:
        pass
    else:  # pragma: no cover
        raise AssertionError("应抛 DeviceError")


def test_latest_before_start_falls_back_and_caches():
    source, _fallback, _device = make_source((3, 4, 5))
    first = source.latest()
    # 兜底帧已缓存：随后 latest 直接复用，不再兜底
    second = source.latest(max_age=1.0)
    assert first is second
    assert source.health().fallback_count == 1
    assert np.array_equal(second.screen, blank((3, 4, 5)))


def test_fallback_frames_keep_revision_monotonic():
    source, _fallback, _device = make_source()
    assert source.capture().revision == 1
    assert source.capture().revision == 2
    assert source.capture().revision == 3
    assert source.stats().captures == 3


def test_start_to_missing_device_ends_in_fallback():
    device = FakeDevice([blank((9, 8, 7))])
    fallback = OnDemandFrameSource(device, clock=FakeClock())
    source = StreamFrameSource(
        "D:/software/LDPlayer9/adb.exe", "emulator-9999", WIDTH, HEIGHT,
        clock=FakeClock(), fallback=fallback, auto_deploy=False,
        wait_timeout=0.05, connect_timeout=3.0)
    source.start()
    time.sleep(4.0)  # 让连接失败、进入 reconnecting
    health = source.health()
    assert health.state == "reconnecting"
    assert health.reconnects >= 1
    snap = source.capture()  # 重连期间 capture 立即兜底
    assert np.array_equal(snap.screen, blank((9, 8, 7)))
    source.close()


# ---- M5 帧龄看门狗 / 在途卡顿 / 清理健壮（30 分钟长稳回归发现的静默卡死）----

import socket
import subprocess
import pytest


def source_with_clock(clock):
    device = FakeDevice([blank()])
    fallback = OnDemandFrameSource(device, clock=clock)
    return StreamFrameSource(
        "adb", "emulator-test", WIDTH, HEIGHT,
        clock=clock, fallback=fallback, auto_deploy=False, wait_timeout=0.05)


def test_receive_loop_stale_before_first_frame_raises():
    """连接后始终无帧：超过首帧宽限(15s)即判定卡死、触发重连。"""
    clock = FakeClock(start=0.0)
    source = source_with_clock(clock)

    class Sock:
        def recv(self, n):
            clock.advance(2.0)
            raise socket.timeout

    with pytest.raises(ConnectionError, match="静默无帧"):
        source._receive_loop(Sock())


def test_receive_loop_stale_after_frames_raises():
    """曾正常收帧后停推：超过稳态阈值(3s)即判定卡死、触发重连。"""
    clock = FakeClock(start=100.0)
    source = source_with_clock(clock)
    with source._cond:
        source._health.last_frame_at = 100.0

    class Sock:
        def recv(self, n):
            clock.advance(2.0)
            raise socket.timeout

    with pytest.raises(ConnectionError, match="静默无帧"):
        source._receive_loop(Sock())


def test_receive_loop_keeps_healthy_within_stale_budget():
    """recv 偶发超时但帧龄未超阈值：不报错，继续等待。"""
    clock = FakeClock(start=100.0)
    source = source_with_clock(clock)
    with source._cond:
        source._health.last_frame_at = 100.0
    calls = 0

    class Sock:
        def recv(self, n):
            nonlocal calls
            calls += 1
            if calls >= 3:
                raise AssertionError("stop")
            clock.advance(1.0)  # 帧龄 1s、2s，均 <3s
            raise socket.timeout

    try:
        source._receive_loop(Sock())
    except AssertionError:
        pass


def test_frame_timing_counts_inflight_gap():
    """在途无帧期（尚未收到下一帧）须计入 gap，静默卡死立刻可见。"""
    clock = FakeClock(start=17.0)
    source = source_with_clock(clock)
    source._last_good_frame_at = 10.0
    timing = source.frame_timing()
    assert timing["current_age_s"] == 7.0
    assert timing["gaps_over_1s"] == 1
    assert timing["gap_seconds"] == 7.0
    assert timing["max_ms"] == 7000.0


def test_cleanup_swallows_adb_failure(monkeypatch):
    """adb server 假死（命令超时）时清理仍不抛、套接字/forward 复位，避免 close exit=1。"""
    clock = FakeClock()
    source = source_with_clock(clock)
    source._sock = socket.socket()
    source._bound_port = 1234
    source._forward_established = True

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("adb", 1)

    monkeypatch.setattr(subprocess, "run", boom)
    source._cleanup_connection()  # 不抛
    assert source._sock is None
    assert source._forward_established is False  # forward 已清理、标记复位


def test_receive_loop_counts_empty_and_corrupt_frames():
    """空 JPEG(仅 SOI/EOI) 与损坏 JPEG 计入坏帧、不崩溃，随后正常帧仍被接收。"""
    import cv2
    clock = FakeClock(start=10.0)
    source = source_with_clock(clock)
    ok, encoded = cv2.imencode(".jpg", blank((31, 42, 53)))
    assert ok
    empty_frame = b"\xff\xd8\xff\xd9"
    corrupt_frame = b"\xff\xd8" + b"xxxx" + b"\xff\xd9"
    stream = empty_frame + corrupt_frame + encoded.tobytes()

    class Sock:
        def __init__(self):
            self.sent = False

        def recv(self, n):
            if not self.sent:
                self.sent = True
                return stream
            return b""

    try:
        source._receive_loop(Sock())
    except ConnectionError:
        pass
    health = source.health()
    assert health.bad_frames == 2
    assert health.frames_received == 1
    assert source._latest is not None


# ---- 不降级模式：等待帧流冷启动/重连恢复（20s 总预算），而非 0.5s 即误杀 ----

def test_capture_without_fallback_waits_for_late_start_frame():
    """帧流冷启动（STARTING）后在预算内出帧：capture 等到帧、不抛错、不计兜底。"""
    clock = FakeClock()
    source = StreamFrameSource(
        "adb", "emulator-test", WIDTH, HEIGHT, clock=clock,
        fallback=None, auto_deploy=False, wait_timeout=0.05,
        unavailable_timeout=1.0)
    with source._cond:
        source._health.state = STREAM_STATE_STARTING
        source._cond.notify_all()

    def inject():
        time.sleep(0.15)  # 冷启动延迟，落在 1s 预算内
        with source._cond:
            source._revision += 1
            source._latest = FrameSnapshot(
                blank((4, 5, 6)), source._revision, clock())
            source._health.state = STREAM_STATE_HEALTHY
            source._cond.notify_all()

    threading.Thread(target=inject, daemon=True).start()
    snap = source.capture()
    assert np.array_equal(snap.screen, blank((4, 5, 6)))
    assert source.health().fallback_count == 0


def test_capture_without_fallback_raises_after_budget():
    """帧流持续无帧超过总预算（高效方案确实不可用）：等待预算后才抛 DeviceError。"""
    source = StreamFrameSource(
        "adb", "emulator-test", WIDTH, HEIGHT, clock=FakeClock(),
        fallback=None, auto_deploy=False, wait_timeout=0.05,
        unavailable_timeout=0.3)
    with source._cond:
        source._health.state = STREAM_STATE_RECONNECTING
    started = time.perf_counter()
    with pytest.raises(DeviceError):
        source.capture()
    assert time.perf_counter() - started >= 0.25  # 确实等了预算，而非立即抛


def test_capture_with_fallback_returns_quickly_during_reconnect():
    """允许降级时行为不变：重连期间仅等 wait_timeout 即 screencap 兜底，不等总预算。"""
    device = FakeDevice([blank((8, 8, 8))])
    fallback = OnDemandFrameSource(device, clock=FakeClock())
    source = StreamFrameSource(
        "adb", "emulator-test", WIDTH, HEIGHT, clock=FakeClock(),
        fallback=fallback, auto_deploy=False, wait_timeout=0.05,
        unavailable_timeout=5.0)
    with source._cond:
        source._health.state = STREAM_STATE_RECONNECTING
    started = time.perf_counter()
    snap = source.capture()
    assert time.perf_counter() - started < 1.0
    assert np.array_equal(snap.screen, blank((8, 8, 8)))


# ---- 显式无损取帧（颜色敏感 OCR 绕过 minicap JPEG 4:2:0）----

def test_capture_lossless_uses_dedicated_lossless_source():
    """capture_lossless 走独立无损帧源，不经过 fallback_count / frame-fallback。"""
    device = FakeDevice([blank((11, 22, 33))])
    lossless = OnDemandFrameSource(device, clock=FakeClock())
    source = StreamFrameSource(
        "adb", "emulator-test", WIDTH, HEIGHT, clock=FakeClock(),
        fallback=None, lossless=lossless, auto_deploy=False, wait_timeout=0.05)
    snap = source.capture_lossless()
    assert np.array_equal(snap.screen, blank((11, 22, 33)))
    # 无损取帧是业务显式要求，不计入"自动降级"计数
    assert source.health().fallback_count == 0


def test_capture_lossless_without_source_raises():
    """未配置无损通道时 capture_lossless 抛 DeviceError（fail-closed）。"""
    source = StreamFrameSource(
        "adb", "emulator-test", WIDTH, HEIGHT, clock=FakeClock(),
        fallback=None, lossless=None, auto_deploy=False, wait_timeout=0.05)
    with pytest.raises(DeviceError):
        source.capture_lossless()
