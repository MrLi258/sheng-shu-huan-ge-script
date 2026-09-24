"""StreamFrameSource 降级与状态机单测（spec 007 US5 / M2）。

真实 minicap 连接/收帧由真机 smoke 与 M5 回归覆盖（协议同 M0 benchmark）；
本文件只验证：未启动/断连时 capture 走 screencap 兜底、revision 记账、错误上抛。
"""
from __future__ import annotations

import time

import numpy as np

from shengshu_bot.device import DeviceError, FakeDevice
from shengshu_bot.frame import (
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
