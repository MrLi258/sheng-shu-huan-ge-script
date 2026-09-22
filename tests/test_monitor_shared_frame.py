"""spec 007 US2 弹窗监测共享帧/固定节拍测试，对应 T019（C1/D2）。"""
import threading
import time

import numpy as np

from shengshu_bot.frame import OnDemandFrameSource
from shengshu_bot.orchestration.interrupts import PopupDefinition
from shengshu_bot.orchestration.popup_monitor import PopupMonitor


class ScriptedDevice:
    def __init__(self):
        self.shots = 0
        self.clean = np.zeros((1280, 720, 3), np.uint8)
        self.popup = np.full((1280, 720, 3), 7, np.uint8)
        self.frame = self.clean

    def screenshot(self):
        self.shots += 1
        return self.frame.copy()


class RecordingRecognizer:
    def __init__(self):
        self.revisions: list[int] = []
        self.calls = 0
        self.sustain_seen: list[tuple] = []

    def detect(self, screen, definitions, enabled, *, mode: str = "full", frame_revision: int = -1, differ=None):
        found, _ = self.detect_tracks(
            screen, definitions, enabled, mode=mode, frame_revision=frame_revision,
            differ=differ, sustain_ids=())
        return found

    def detect_tracks(self, screen, definitions, enabled, *, mode: str = "full",
                      frame_revision: int = -1, differ=None, sustain_ids=()):
        self.revisions.append(frame_revision)
        self.calls += 1
        self.sustain_seen.append(tuple(sustain_ids))
        # 以画面像素标记判定弹窗，避免依赖 revision 猜测
        if int(screen[0, 0, 0]) == 7:
            return [(definitions["p"], object())], []
        return [], list(enabled)


def _build(period, device, frame_source=None, sustain_provider=None):
    definition = PopupDefinition(
        id="p", priority=100, task="t", workflow="main", detection=None,
        poll_interval_seconds=period,
    )
    recognizer = RecordingRecognizer()
    collected = []
    errors = []
    monitor = PopupMonitor(
        device, recognizer, {"p": definition}, lambda: ("p",),
        observe=lambda found, skipped=(): (collected.append(found), found)[1],
        on_error=errors.append,
        frame_source=frame_source,
        sustain_provider=sustain_provider,
    )
    return monitor, recognizer, collected, errors


def test_monitor_reuses_fresh_worker_frame_without_screenshot():
    device = ScriptedDevice()
    source = OnDemandFrameSource(device)
    monitor, recognizer, _, errors = _build(0.5, device, source)

    snap = source.capture()          # 工作线程刚拍下一帧
    assert snap.revision == 1 and device.shots == 1

    monitor.start()
    time.sleep(0.15)                 # 仅够第一轮（period=0.5），第一轮立即执行
    monitor.stop()

    assert not errors
    assert recognizer.calls == 1
    assert recognizer.revisions[0] == 1   # 消费的是工作线程那帧
    assert device.shots == 1               # monitor 零额外设备截图
    assert source.stats().reuses >= 1


def test_monitor_self_captures_stale_frame_and_finds_popup():
    device = ScriptedDevice()
    device.frame = device.popup      # 工作线程长等待期间弹出弹窗
    source = OnDemandFrameSource(device)
    monitor, recognizer, collected, errors = _build(0.03, device, source)

    monitor.start()                  # 从无帧开始，monitor 必须自取
    time.sleep(0.15)
    monitor.stop()

    assert not errors
    assert recognizer.calls >= 1
    assert device.shots >= 1              # 超龄/无帧时 monitor 自取
    assert recognizer.revisions[0] >= 1
    assert any(found for found in collected)  # 发现弹窗


def test_monitor_does_not_capture_while_worker_holds_lock():
    device = ScriptedDevice()
    source = OnDemandFrameSource(device)
    monitor, recognizer, _, errors = _build(0.05, device, source)

    source.capture()                      # rev1，shots=1
    assert device.shots == 1

    inside = threading.Event()

    def hold_lock():                      # 模拟工作线程持锁执行密集动作
        with source._lock:
            inside.set()
            time.sleep(0.2)

    worker = threading.Thread(target=hold_lock)
    worker.start()
    assert inside.wait(1.0)

    monitor.start()
    time.sleep(0.1)                       # monitor 取帧阻塞在帧源锁上，不得并发截图
    assert device.shots == 1
    assert recognizer.calls == 0

    worker.join()
    time.sleep(0.05)                      # 锁释放后 monitor 完成本轮
    monitor.stop()
    assert not errors
    assert recognizer.calls >= 1


def test_monitor_passes_sustain_candidates_into_detection():
    """monitor 每拍把 handler 的待稳定候选（sustain_ids）传给 detect_tracks。"""
    device = ScriptedDevice()
    device.frame = device.popup
    source = OnDemandFrameSource(device)
    monitor, recognizer, _, errors = _build(
        0.03, device, source, sustain_provider=lambda: ("p",))

    monitor.start()
    time.sleep(0.15)
    monitor.stop()

    assert not errors
    assert recognizer.calls >= 1
    assert ("p",) in recognizer.sustain_seen
