"""FrameSource 共享帧源测试（spec 007，契约 C1）。"""
import pytest

import numpy as np

from shengshu_bot.device import DeviceError, FakeDevice
from shengshu_bot.frame import FrameSnapshot, OnDemandFrameSource


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def make_device():
    screen = np.zeros((1280, 720, 3), dtype=np.uint8)
    return FakeDevice([screen])


def test_first_latest_captures_a_frame():
    source = OnDemandFrameSource(make_device(), clock=FakeClock())
    snapshot = source.latest(max_age=0.5)
    assert isinstance(snapshot, FrameSnapshot)
    assert snapshot.revision == 1
    assert snapshot.screen.shape == (1280, 720, 3)


def test_capture_increments_revision_monotonic():
    source = OnDemandFrameSource(make_device(), clock=FakeClock())
    assert source.capture().revision == 1
    assert source.capture().revision == 2
    assert source.capture().revision == 3


def test_latest_reuses_fresh_frame_without_device_call():
    device = make_device()
    source = OnDemandFrameSource(device, clock=FakeClock())
    first = source.capture()
    calls_before = len(device.actions)
    reused = source.latest(max_age=0.5)
    assert reused is first
    assert reused.revision == first.revision
    # 复用路径不得产生任何设备调用
    assert len(device.actions) == calls_before


def test_latest_with_none_max_age_always_reuses_cached():
    clock = FakeClock()
    source = OnDemandFrameSource(make_device(), clock=clock)
    first = source.capture()
    clock.advance(3600)
    assert source.latest(max_age=None).revision == first.revision


def test_latest_captures_new_frame_when_stale():
    clock = FakeClock()
    source = OnDemandFrameSource(make_device(), clock=clock)
    first = source.capture()
    clock.advance(0.6)
    refreshed = source.latest(max_age=0.5)
    assert refreshed.revision == first.revision + 1
    assert refreshed.captured_at > first.captured_at


def test_latest_returns_snapshot_not_none_even_before_capture():
    source = OnDemandFrameSource(make_device(), clock=FakeClock())
    assert source.latest() is not None


def test_capture_failure_does_not_increment_revision():
    class FlakyDevice(FakeDevice):
        def __init__(self):
            super().__init__([np.zeros((1280, 720, 3), dtype=np.uint8)])
            self.fail_next = True

        def screenshot(self):
            if self.fail_next:
                self.fail_next = False
                raise DeviceError("transient capture failure")
            return super().screenshot()

    clock = FakeClock()
    source = OnDemandFrameSource(FlakyDevice(), clock=clock)
    with pytest.raises(DeviceError):
        source.capture()
    stats = source.stats()
    assert stats.captures == 0
    assert source.capture().revision == 1


def test_stats_counts_conserve_with_calls():
    clock = FakeClock()
    source = OnDemandFrameSource(make_device(), clock=clock)
    source.capture()                       # 1 capture
    source.latest(max_age=1.0)             # reuse
    source.latest(max_age=1.0)             # reuse
    clock.advance(2.0)
    source.latest(max_age=1.0)             # stale -> capture
    stats = source.stats()
    assert stats.captures == 2
    assert stats.reuses == 2
    assert stats.captures + stats.reuses == 4


def test_stats_records_capture_latency_percentiles_and_frame_age():
    clock = FakeClock()
    source = OnDemandFrameSource(make_device(), clock=clock)
    source.capture()
    clock.advance(0.1)
    source.latest(max_age=1.0)
    stats = source.stats()
    assert stats.capture_ms_p50 > 0
    assert stats.capture_ms_p95 >= stats.capture_ms_p50
    assert stats.last_frame_age_ms == pytest.approx(100.0, abs=1.0)


def test_stats_returns_isolated_snapshot():
    source = OnDemandFrameSource(make_device(), clock=FakeClock())
    source.capture()
    first = source.stats()
    source.capture()
    second = source.stats()
    assert first.captures == 1
    assert second.captures == 2
