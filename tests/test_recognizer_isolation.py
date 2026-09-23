"""spec 007 US4 识别异常隔离（T029/T031/T032）。

覆盖：
- 单弹窗 OCR / 模板识别抛错只影响该弹窗，其余弹窗 100% 检出；
- PopupHealth 状态机 healthy→failing→circuit_open→（冷却 30s）half-open→healthy；
- 熔断期 circuit_skipped 计数、不调用识别；动作门禁 fast 通道不被熔断致盲；
- OCR 锚点条件白名单求值器（替换 eval）；
- monitor 线程单轮异常不自杀：设备级有限退避、识别级继续、持续设备故障 fail-closed。
"""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from shengshu_bot.device import DeviceError
from shengshu_bot.frame import FrameDiffer
from shengshu_bot.geometry import NormalizedRegion, PixelRegion
from shengshu_bot.orchestration.interrupts import PopupDefinition, PopupRecognizer
from shengshu_bot.orchestration.popup_monitor import PopupMonitor
from shengshu_bot.vision import MatchResult, TemplateSpec

W, H = 720, 1280
BLACK = np.zeros((H, W, 3), np.uint8)


class Clock:
    def __init__(self, v=0.0):
        self.v = v

    def monotonic(self):
        return self.v


class CollectSink:
    def __init__(self):
        self.events = []

    def publish(self, name, **payload):
        self.events.append((name, payload))

    def names(self):
        return [n for n, _ in self.events]


class FakeVision:
    def __init__(self, exploding=()):
        self.exploding = set(exploding)

    def match(self, screen, spec, screen_revision=-1):
        if spec.state in self.exploding:
            raise RuntimeError("template boom for " + spec.state)
        return MatchResult(spec.name, .99, (10, 10), (0, 0, 20, 20), spec.state, screen_revision=screen_revision)


class ExplodingOcr:
    def __init__(self):
        self.calls = 0

    def recognize(self, screen, region, preprocess=None):
        self.calls += 1
        raise RuntimeError("ocr engine down")


class OkOcr:
    def __init__(self, text="拍卖", conf=.99):
        self.text, self.conf, self.calls = text, conf, 0

    def recognize(self, screen, region, preprocess=None):
        self.calls += 1
        return SimpleNamespace(text=self.text, confidence=self.conf)


def template_def(pid: str) -> PopupDefinition:
    region = NormalizedRegion(0, 0, 1, 1)
    spec = TemplateSpec(f"{pid}:0", Path("unused.png"), pid, region, .9)
    return PopupDefinition(pid, 1, pid, "main", spec, anchors=(spec,), anchor_mode="all",
                           uses_ocr=False, template_probes=(None,), anchor_regions=(region,), stable_hits=1)


def ocr_def(pid: str, pattern: str = "拍卖") -> PopupDefinition:
    pr = PixelRegion(260, 500, 200, 60)
    ocr = SimpleNamespace(type="ocr", data={"region": pr, "minimum_confidence": .8, "preprocess": {}})
    regex = SimpleNamespace(type="regex", data={"pattern": pattern})
    nregion = NormalizedRegion(260 / W, 500 / H, 460 / W, 560 / H)
    anchor = (ocr, regex, "accepted and matched")
    region = NormalizedRegion(0, 0, 1, 1)
    spec = TemplateSpec(f"{pid}:0", Path("unused.png"), pid, region, .9)
    return PopupDefinition(pid, 1, pid, "main", spec, anchors=(anchor,), anchor_mode="all",
                           uses_ocr=True, template_probes=(None,), anchor_regions=(nregion,), stable_hits=1)


# ---------- T029/T030：单弹窗异常隔离 ----------

def test_ocr_failure_isolated_other_popup_still_detected():
    clock, sink = Clock(), CollectSink()
    rec = PopupRecognizer(FakeVision(), clock=clock.monotonic, event_sink=sink)
    rec.ocr_service = ExplodingOcr()
    defs = {"good": template_def("good"), "bad": ocr_def("bad")}
    found = rec.detect(BLACK, defs, ("good", "bad"))
    assert [d.id for d, _ in found] == ["good"]
    assert rec.health["bad"].state == "failing"
    assert rec.health["bad"].consecutive_failures == 1
    assert "ocr engine down" in rec.health["bad"].last_error
    assert rec.health["good"].state == "healthy"
    assert "popup-detect-error" in sink.names()
    assert sink.events and all("base64" not in str(p) for _, p in sink.events)


def test_template_failure_isolated():
    rec = PopupRecognizer(FakeVision(exploding={"bad"}), clock=Clock().monotonic, event_sink=CollectSink())
    defs = {"good": template_def("good"), "bad": template_def("bad")}
    found = rec.detect(BLACK, defs, ("good", "bad"))
    assert [d.id for d, _ in found] == ["good"]
    assert rec.health["bad"].state == "failing"


def test_circuit_opens_after_threshold_and_then_skips():
    from shengshu_bot.orchestration.interrupts import HEALTH_FAILURE_THRESHOLD
    clock, sink = Clock(), CollectSink()
    ocr = ExplodingOcr()
    rec = PopupRecognizer(FakeVision(), clock=clock.monotonic, event_sink=sink)
    rec.ocr_service = ocr
    defs = {"bad": ocr_def("bad")}
    for _ in range(HEALTH_FAILURE_THRESHOLD):
        rec.detect(BLACK, defs, ("bad",))
    assert rec.health["bad"].state == "circuit_open"
    assert sink.names().count("popup-circuit-open") == 1
    calls_before, skipped_before = ocr.calls, rec.stats.circuit_skipped
    found = rec.detect(BLACK, defs, ("bad",))  # 冷却未到：跳过且不调用识别
    assert found == []
    assert ocr.calls == calls_before
    assert rec.stats.circuit_skipped == skipped_before + 1


def test_half_open_recovers_after_cooldown():
    from shengshu_bot.orchestration.interrupts import HEALTH_FAILURE_THRESHOLD, HEALTH_COOLDOWN_SECONDS
    clock, sink = Clock(), CollectSink()
    rec = PopupRecognizer(FakeVision(), clock=clock.monotonic, event_sink=sink)
    rec.ocr_service = ExplodingOcr()
    defs = {"bad": ocr_def("bad", pattern="拍卖")}
    for _ in range(HEALTH_FAILURE_THRESHOLD):
        rec.detect(BLACK, defs, ("bad",))
    assert rec.health["bad"].state == "circuit_open"
    clock.v += HEALTH_COOLDOWN_SECONDS
    rec.ocr_service = OkOcr(text="拍卖", conf=.99)  # 服务恢复
    found = rec.detect(BLACK, defs, ("bad",))
    assert rec.health["bad"].state == "healthy"
    assert rec.health["bad"].consecutive_failures == 0
    assert [d.id for d, _ in found] == ["bad"]
    assert "popup-recovered" in sink.names()


def test_fast_gate_not_blinded_by_open_circuit():
    """硬契约：熔断只作用于后台 full 轮询；动作前 fast 门禁无条件看画面，绝不被致盲。"""
    from shengshu_bot.orchestration.interrupts import HEALTH_FAILURE_THRESHOLD
    clock, sink = Clock(), CollectSink()
    vision = FakeVision(exploding={"bad"})
    rec = PopupRecognizer(vision, clock=clock.monotonic, event_sink=sink)
    defs = {"bad": template_def("bad")}
    for _ in range(HEALTH_FAILURE_THRESHOLD):
        rec.detect(BLACK, defs, ("bad",), mode="full")
    assert rec.health["bad"].state == "circuit_open"
    vision.exploding = set()  # 视觉恢复，但未过冷却
    found = rec.detect(BLACK, defs, ("bad",), mode="fast")
    assert [d.id for d, _ in found] == ["bad"]


def test_open_circuit_keeps_other_full_popups_detected():
    from shengshu_bot.orchestration.interrupts import HEALTH_FAILURE_THRESHOLD
    rec = PopupRecognizer(FakeVision(exploding={"bad"}), clock=Clock().monotonic, event_sink=CollectSink())
    defs = {"good": template_def("good"), "bad": template_def("bad")}
    for _ in range(HEALTH_FAILURE_THRESHOLD):
        rec.detect(BLACK, defs, ("good", "bad"))
    found = rec.detect(BLACK, defs, ("good", "bad"))
    assert [d.id for d, _ in found] == ["good"]


# ---------- T031：OCR 锚点条件白名单求值（替换 eval） ----------

def test_anchor_condition_evaluator():
    from shengshu_bot.orchestration.interrupts import evaluate_anchor_condition
    t = {"accepted": True, "matched": True}
    f = {"accepted": False, "matched": True}
    assert evaluate_anchor_condition("accepted and matched", t) is True
    assert evaluate_anchor_condition("accepted and matched", f) is False
    assert evaluate_anchor_condition("accepted or matched", f) is True
    assert evaluate_anchor_condition("not accepted", f) is True
    assert evaluate_anchor_condition("matched and not accepted", f) is True
    assert evaluate_anchor_condition("(accepted or matched) and accepted",
                                     {"accepted": True, "matched": False}) is True


def test_anchor_condition_rejects_illegal():
    from shengshu_bot.orchestration.interrupts import validate_anchor_condition
    assert validate_anchor_condition("accepted and matched") is True
    for bad in ['__import__("os")', "accepted & matched", "accepted + 1", "foo",
                "accepted; import os", "matched and "]:
        assert validate_anchor_condition(bad) is False, bad


# ---------- T032：monitor 线程异常不自杀 ----------

class FlakyFrameSource:
    def __init__(self, failures):
        self.failures, self.calls = failures, 0

    def latest(self, max_age=None):
        self.calls += 1
        if self.calls <= self.failures:
            raise DeviceError("capture boom")
        return SimpleNamespace(screen=BLACK, revision=self.calls)


class AlwaysFrame:
    def latest(self, max_age=None):
        return SimpleNamespace(screen=BLACK, revision=1)


def test_monitor_survives_device_errors_then_recovers():
    rec = PopupRecognizer(FakeVision())
    seen = []

    def observe(found, skipped=()):
        for d, _ in found:
            seen.append(d.id)
        return found

    fs, errors = FlakyFrameSource(failures=3), []
    mon = PopupMonitor(None, rec, {"good": template_def("good")}, lambda: ("good",),
                       observe=observe, on_error=errors.append, frame_source=fs, differ=FrameDiffer())
    mon.start()
    time.sleep(2.0)
    try:
        assert mon._thread.is_alive()
        assert len(errors) >= 3
        assert "good" in seen
    finally:
        mon.stop()


class WildRecognizer:
    def __init__(self):
        self.calls = 0

    def detect_tracks(self, *a, **k):
        self.calls += 1
        if self.calls <= 3:
            raise RuntimeError("unexpected recognition bug")
        return [], ()


def test_monitor_survives_unexpected_recognition_errors():
    rec, errors = WildRecognizer(), []
    mon = PopupMonitor(None, rec, {}, lambda: (), on_error=errors.append,
                       frame_source=AlwaysFrame(), differ=FrameDiffer())
    mon.start()
    time.sleep(2.0)
    try:
        assert mon._thread.is_alive()
        assert rec.calls > 3
    finally:
        mon.stop()


def test_monitor_gives_up_after_persistent_device_failure():
    from shengshu_bot.orchestration.popup_monitor import MONITOR_MAX_DEVICE_FAILURES
    rec = PopupRecognizer(FakeVision())
    fs, errors = FlakyFrameSource(failures=10 ** 6), []
    mon = PopupMonitor(None, rec, {"good": template_def("good")}, lambda: ("good",),
                       on_error=errors.append, frame_source=fs, differ=FrameDiffer())
    mon.start()
    time.sleep(3.5)
    try:
        assert not mon._thread.is_alive()  # 设备持续不可用：fail-closed 停止，等人工/重启
        assert len(errors) >= MONITOR_MAX_DEVICE_FAILURES
    finally:
        mon.stop()
