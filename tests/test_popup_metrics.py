"""spec 007 US6 检测时延可观测：周期 popup-monitor-stats 事件与 stats 快照（T037/T038）。

帧源/检测计数的细粒度断言由 test_frame_source / test_recognizer_pipeline 覆盖；
本文件只验证 US6 新增的"按周期聚合、发 popup-monitor-stats"行为。
"""
from __future__ import annotations
import time
from types import SimpleNamespace

import numpy as np

from shengshu_bot.frame import FrameSnapshot, FrameSourceStats
from shengshu_bot.orchestration.interrupts import DetectionStats
from shengshu_bot.orchestration.popup_monitor import PopupMonitor

W, H = 720, 1280


class Clock:
    def __init__(self, start=0.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Sink:
    def __init__(self):
        self.events = []

    def publish(self, event_type, **payload):
        self.events.append((event_type, payload))


class StubFrameSource:
    def __init__(self, clock, screen, step):
        self.clock, self.screen, self.step = clock, screen, step
        self.calls = 0

    def latest(self, max_age=None):
        self.calls += 1
        self.clock.advance(self.step)  # 每拍推进 clock，模拟时间流逝
        return FrameSnapshot(self.screen, self.calls, self.clock.now)

    def stats(self):
        return FrameSourceStats(captures=2, reuses=3, last_frame_age_ms=5.0)


class StubRecognizer:
    def __init__(self):
        self.stats = DetectionStats(rounds=1, template_matches=1)

    def detect_tracks(self, screen, definitions, enabled, **kwargs):
        return [], []


def _monitor(clock, sink, source, poll):
    recognizer = StubRecognizer()
    definitions = {'p': SimpleNamespace(id='p', poll_interval_seconds=poll)}
    return PopupMonitor(
        None, recognizer, definitions, lambda: ('p',),
        observe=lambda found, skipped=None: None,
        frame_source=source, event_sink=sink,
        stats_interval=30.0, clock=clock)


def test_monitor_publishes_periodic_stats():
    """每拍推进 31s(>interval 30s)：持续周期发 popup-monitor-stats，载荷含两类 stats 快照。"""
    clock = Clock(0.0)
    sink = Sink()
    screen = np.zeros((H, W, 3), np.uint8)
    source = StubFrameSource(clock, screen, step=31.0)
    monitor = _monitor(clock, sink, source, poll=0.02)
    monitor.start()
    time.sleep(0.5)  # 约 25 拍，每拍都满足周期
    monitor.stop()
    stats_events = [e for e in sink.events if e[0] == 'popup-monitor-stats']
    assert len(stats_events) >= 2  # last_stats_at 正确重置、周期再发
    _, payload = stats_events[0]
    assert payload['detection'].template_matches == 1
    assert payload['frame_source'].captures == 2


def test_monitor_no_stats_before_interval():
    """每拍仅推进 1s、总流逝 <30s：不发 popup-monitor-stats。"""
    clock = Clock(0.0)
    sink = Sink()
    screen = np.zeros((H, W, 3), np.uint8)
    source = StubFrameSource(clock, screen, step=1.0)
    monitor = _monitor(clock, sink, source, poll=0.05)
    monitor.start()
    time.sleep(0.3)  # 约 6 拍，clock 累计约 6s <30
    monitor.stop()
    assert not [e for e in sink.events if e[0] == 'popup-monitor-stats']
