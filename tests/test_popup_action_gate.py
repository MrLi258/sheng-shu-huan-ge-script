"""spec 007 US1 动作前门禁（action gate）测试。

T010：七项行为契约（pending drain / instant 命中重试 / fast 不触达 OCR / 超预算 fail-open /
DRY_RUN 不动作 / CONFIRM 门禁在确认之后 / 禁点优先于门禁）。
T011：SC-001 参数化 100 组随机注入，断言弹窗存活期间任务零错误点击。
"""
from __future__ import annotations

import random

import cv2
import numpy as np
import pytest
import yaml

from shengshu_bot.device import FakeDevice
from shengshu_bot.frame import OnDemandFrameSource
from shengshu_bot.geometry import NormalizedRegion
from shengshu_bot.orchestration.interrupts import PopupDefinition, PopupRecognizer
from shengshu_bot.orchestration.popup_handler import ACTION_GATE_FAST_BUDGET_SECONDS, ACTION_GATE_FRAME_MAX_AGE, NestedPopupHandler
from shengshu_bot.runtime import RunMode, TaskContext, TaskStatus
from shengshu_bot.vision import TemplateSpec, VisionEngine
from shengshu_bot.workflow import WorkflowExecutor
from shengshu_bot.workflow.library import WorkflowLibrary
@pytest.fixture(autouse=True)
def _relax_fast_budget(request, monkeypatch):
    """单测验证门禁逻辑，不应依赖 30ms 墙钟预算：调度抖动/GC 会偶发使 fast 检测超预算而 fail-open，
    让本应拦截的用例随机放行。测试中放宽预算以确定性验证逻辑；真实时效预算由代码常量与基准守护。"""
    from shengshu_bot.orchestration import popup_handler as _ph
    monkeypatch.setattr(_ph, "ACTION_GATE_FAST_BUDGET_SECONDS", 10.0)
    # 测试模块以 from-import 持有同名常量副本（fail-open 用例 slow_clock 依赖），需同步放宽
    monkeypatch.setattr(request.module, "ACTION_GATE_FAST_BUDGET_SECONDS", 10.0, raising=False)


W, H = 720, 1280

# 任务目标（四个常驻入口，弹窗帧也保留，模拟"弹窗未盖住目标"的最坏情况）
ENTRY_POINTS = {"e0": (120, 300), "e1": (600, 300), "e2": (120, 900), "e3": (600, 900)}
# 两个弹窗各自的锚点与关闭按钮
POPUPS = {
    "a": {"anchor": (305, 505), "close": (615, 375)},
    "b": {"anchor": (305, 715), "close": (115, 1000)},
}
TOL = 22


def _patch(canvas, rng, cx, cy, size=30):
    half = size // 2
    patch = rng.integers(0, 255, (size, size, 3), np.uint8)
    canvas[cy - half:cy + half, cx - half:cx + half] = patch
    return patch


def _region_around(cx, cy, size=60):
    return {"x": cx - size // 2, "y": cy - size // 2, "width": size, "height": size}


def _near(x, y, points):
    return any(abs(x - px) <= TOL and abs(y - py) <= TOL for px, py in points)


class ScriptedDevice:
    """按 popup_remaining 状态合成画面；tap 关闭按钮减少剩余弹窗帧，弹窗存活时点任务目标记为违规。"""

    def __init__(self, clean, popup_frames, close_points, entry_points):
        self.serial = "scripted"
        self.online = True
        self.clean = clean
        self.popup_frames = popup_frames
        self.close_points = close_points
        self.entry_points = entry_points
        self.active_popup = None
        self.popup_remaining = 0
        self.actions = []
        self.violations = []

    def is_online(self):
        return self.online

    def screenshot(self):
        frame = self.popup_frames[self.active_popup] if self.popup_remaining > 0 else self.clean
        return frame.copy()

    def tap(self, x, y):
        self.actions.append(("tap", int(x), int(y)))
        if self.popup_remaining > 0 and _near(x, y, list(self.entry_points.values())):
            self.violations.append((int(x), int(y)))
        if self.popup_remaining > 0:
            for pid, (cx, cy) in self.close_points.items():
                if abs(x - cx) <= TOL and abs(y - cy) <= TOL:
                    self.popup_remaining -= 1
                    if self.popup_remaining == 0:
                        self.active_popup = None

    def swipe(self, *a, **k):
        self.actions.append(("swipe", a))

    def input_text(self, *a, **k):
        self.actions.append(("input-text", a))

    def start_app(self, *a, **k):
        pass

    def stop_app(self, *a, **k):
        pass

    def display_size(self):
        return W, H


def build_world(tmp_path, popup_ids=("a", "b")):
    rng = np.random.default_rng(20260922)
    library = WorkflowLibrary(tmp_path)

    # 干净底图 + 四个常驻目标
    clean = rng.integers(0, 255, (H, W, 3), np.uint8)
    entry_patches = {name: _patch(clean, rng, cx, cy) for name, (cx, cy) in ENTRY_POINTS.items()}

    # 主任务：顺序点击四个目标
    main_dir = tmp_path / "main"
    main_dir.mkdir(parents=True)
    for name, patch in entry_patches.items():
        cv2.imwrite(str(main_dir / f"{name}.png"), patch)
    main_doc = {
        "schema_version": 2, "id": "main", "name": "main",
        "screen": {"width": W, "height": H}, "variables": {},
        "templates": {name: {"file": f"{name}.png", "threshold": 0.93, "region": _region_around(*pt)}
                      for name, pt in ENTRY_POINTS.items()},
        "workflows": {"main": {"steps": [
            {"id": f"c{i}", "type": "click", "target": {"template": f"e{i}"}} for i in range(4)
        ]}},
    }
    (main_dir / "task.yaml").write_text(yaml.safe_dump(main_doc), encoding="utf-8")

    definitions = {}
    popup_frames = {}
    close_points = {}
    for pid in popup_ids:
        anchor_c = POPUPS[pid]["anchor"]
        close_c = POPUPS[pid]["close"]
        frame = clean.copy()
        anchor_patch = _patch(frame, rng, anchor_c[0], anchor_c[1])
        close_patch = _patch(frame, rng, close_c[0], close_c[1])
        popup_frames[pid] = frame
        close_points[pid] = close_c

        pdir = tmp_path / f"popup-{pid}"
        pdir.mkdir(parents=True)
        cv2.imwrite(str(pdir / "anchor.png"), anchor_patch)
        cv2.imwrite(str(pdir / "close.png"), close_patch)
        close_name = "close"
        pdoc = {
            "schema_version": 2, "id": f"popup-{pid}", "name": f"popup-{pid}",
            "screen": {"width": W, "height": H}, "variables": {},
            "templates": {close_name: {"file": "close.png", "threshold": 0.93, "region": _region_around(*close_c)}},
            "workflows": {"main": {"steps": [
                {"id": "close", "type": "click", "target": {"template": close_name}}
            ]}},
        }
        (pdir / "task.yaml").write_text(yaml.safe_dump(pdoc), encoding="utf-8")
        task = library.resolve(f"popup-{pid}")

        ax, ay = anchor_c
        anchor_spec = TemplateSpec(
            f"{pid}:0", pdir / "anchor.png", pid,
            NormalizedRegion((ax - 30) / W, (ay - 30) / H, (ax + 30) / W, (ay + 30) / H), 0.93,
        )
        definitions[pid] = PopupDefinition(
            id=pid, priority=100 if pid == "a" else 50, task=f"popup-{pid}", workflow="main",
            detection=anchor_spec, poll_interval_seconds=0.01, stable_hits=1, cooldown_seconds=0.0,
            anchors=(anchor_spec,), handler=task,
        )

    device = ScriptedDevice(clean, popup_frames, close_points, ENTRY_POINTS)
    recognizer = PopupRecognizer(VisionEngine())
    handler = NestedPopupHandler(
        definitions, library, recognizer, lambda: tuple(definitions),
        sleep=lambda _: None,
    )

    def make_context(mode=RunMode.EXECUTE, sink=None, forbidden=None):
        frame_source = OnDemandFrameSource(device)
        return TaskContext(
            device, VisionEngine(), mode, W, H, 0.01, forbidden or [], tmp_path,
            workflow_library=library, frame_source=frame_source,
            interrupt_checkpoint=handler.checkpoint,
            interrupt_action_gate=handler.action_gate,
            event_sink=sink,
        )

    return library, definitions, handler, recognizer, device, make_context


class InjectSink:
    """在第 step 个任务点击被提议（_point 之后、gate 之前）时注入弹窗，停留 K 次关闭。"""

    def __init__(self, device, step, popup_id, remain):
        self.device = device
        self.step = step
        self.popup_id = popup_id
        self.remain = remain
        self.proposed = 0
        self.injected = False
        self.gated = []

    def publish(self, event, **kw):
        if event == "action-proposed" and str(kw.get("node_id", "")).startswith("c"):
            if not self.injected and self.proposed == self.step:
                self.injected = True
                self.device.active_popup = self.popup_id
                self.device.popup_remaining = self.remain
            self.proposed += 1
        elif event == "popup-action-gated":
            self.gated.append(kw)


def run_once(tmp_path, popup_id, step, remain, mode=RunMode.EXECUTE, confirm=None, forbidden=None):
    library, definitions, handler, recognizer, device, make_context = build_world(tmp_path)
    sink = InjectSink(device, step, popup_id, remain) if mode == RunMode.EXECUTE else None
    context = make_context(mode=mode, sink=sink, forbidden=forbidden)
    if mode == RunMode.CONFIRM:
        # CONFIRM：在第一次（任务点击）确认的瞬间弹窗出现，验证门禁发生在确认之后；
        # 弹窗自身的关闭点击也会走确认，此时不得再次注入
        injected = {"value": False}

        def _confirm(prompt):
            if not injected["value"]:
                injected["value"] = True
                device.active_popup = popup_id
                device.popup_remaining = remain
            return True if confirm is None else confirm(prompt)

        context.confirm = _confirm
    result = WorkflowExecutor().run(library.resolve("main"), context)
    return result, device, sink, handler, recognizer, definitions, context, library


# ---------- T011：SC-001 100 组随机注入，零错误点击 ----------

@pytest.mark.parametrize("case", range(100))
def test_sc001_no_task_tap_while_popup_alive(tmp_path, case):
    rng = random.Random(20260922 + case)
    popup_id = rng.choice(["a", "b"])
    step = rng.randrange(4)
    remain = rng.randrange(1, 4)
    result, device, sink, *_ = run_once(tmp_path, popup_id, step, remain)
    assert result.status == TaskStatus.SUCCESS, result.message
    # 弹窗存活期间绝不允许点到任务目标
    assert device.violations == [], (popup_id, step, remain, device.actions)
    # 四个任务点击全部落到各自目标
    entry_taps = [(x, y) for _, x, y in [(a, *a[1:]) for a in device.actions if a[0] == "tap"]
                  if _near(x, y, list(ENTRY_POINTS.values()))]
    assert len(entry_taps) == 4, device.actions
    # 关闭点击次数恰好等于停留帧数，且全部命中该弹窗关闭按钮
    close_xy = POPUPS[popup_id]["close"]
    close_taps = [(x, y) for _, x, y in [(a, *a[1:]) for a in device.actions if a[0] == "tap"]
                  if abs(x - close_xy[0]) <= TOL and abs(y - close_xy[1]) <= TOL]
    assert len(close_taps) == remain, device.actions
    assert sink.injected and any(not g["allowed"] for g in sink.gated)


# ---------- T010(a)：monitor 已入队的 pending 弹窗在门禁首轮被 drain ----------

def test_gate_drains_pending_popup_before_action(tmp_path):
    library, definitions, handler, recognizer, device, make_context = build_world(tmp_path)
    device.active_popup = "a"
    device.popup_remaining = 1
    context = make_context()
    found = recognizer.detect(device.screenshot(), definitions, ("a",), mode="fast")
    assert found and handler.observe(found)
    executor = WorkflowExecutor()
    executor._task = library.resolve("main")
    executor._context = context
    result = handler.action_gate(executor, node_id="c0", action_kind="tap")
    assert not result.allowed and "a" in result.drained
    assert device.popup_remaining == 0
    first = device.actions[0]
    assert first[0] == "tap" and abs(first[1] - POPUPS["a"]["close"][0]) <= TOL


# ---------- T010(b)：当前帧新弹窗 fast 命中 -> 拦截、处理、节点重试成功 ----------

def test_gate_instant_detects_new_popup_and_node_retries(tmp_path):
    result, device, sink, *_ = run_once(tmp_path, "a", step=0, remain=1)
    assert result.status == TaskStatus.SUCCESS, result.message
    # 第一个点击必须是关闭按钮，任务入口点击在其后
    assert device.actions[0][0] == "tap"
    assert abs(device.actions[0][1] - POPUPS["a"]["close"][0]) <= TOL
    assert abs(device.actions[0][2] - POPUPS["a"]["close"][1]) <= TOL
    assert any(not g["allowed"] and "a" in g["instant_detected"] for g in sink.gated)
    assert device.violations == []


# ---------- T010(c)：fast 通道绝不触达 OCR ----------

def test_gate_fast_mode_never_runs_ocr(tmp_path):
    library, definitions, handler, recognizer, device, make_context = build_world(tmp_path)

    class SpyOcr:
        calls = 0

        def recognize(self, *a, **k):
            self.calls += 1
            raise AssertionError("fast 门禁不得调用 OCR")

    spy = SpyOcr()
    recognizer.ocr_service = spy
    dummy = definitions["a"].detection
    definitions["o"] = PopupDefinition(
        id="o", priority=1, task="popup-a", workflow="main", detection=dummy,
        anchors=(None,), uses_ocr=True, stable_hits=1, handler=definitions["a"].handler,
    )
    handler.enabled = lambda: ("a", "o")
    context = make_context()
    executor = WorkflowExecutor()
    executor._task = library.resolve("main")
    executor._context = context
    result = handler.action_gate(executor, node_id="c0", action_kind="tap")
    assert result.allowed and spy.calls == 0


# ---------- T010(d)：fast 超 30ms 预算 -> budget_exceeded 且放行（fail-open 于时效） ----------

def test_gate_fails_open_when_fast_budget_exceeded(tmp_path):
    library, definitions, handler, recognizer, device, make_context = build_world(tmp_path)
    ticks = [0.0]

    def slow_clock():
        ticks[0] += ACTION_GATE_FAST_BUDGET_SECONDS * 2
        return ticks[0]

    handler.clock = slow_clock
    context = make_context()
    executor = WorkflowExecutor()
    executor._task = library.resolve("main")
    executor._context = context
    result = handler.action_gate(executor, node_id="c0", action_kind="tap")
    assert result.budget_exceeded and result.allowed
    assert device.actions == []


# ---------- T010(e)：DRY_RUN 只计划，不检测处理、不动作 ----------

def test_gate_dry_run_does_nothing(tmp_path):
    library, definitions, handler, recognizer, device, make_context = build_world(tmp_path)
    device.active_popup = "a"
    device.popup_remaining = 1
    context = make_context(mode=RunMode.DRY_RUN)
    executor = WorkflowExecutor()
    executor._task = library.resolve("main")
    executor._context = context
    result = handler.action_gate(executor, node_id="c0", action_kind="tap")
    assert result.allowed and not result.drained and not result.instant_detected
    assert device.actions == []


# ---------- T010(f)：CONFIRM 模式门禁发生在用户确认之后 ----------

def test_gate_runs_after_confirm(tmp_path):
    confirmed = {"value": False}
    result, device, sink, *_ = run_once(
        tmp_path, "b", step=0, remain=1, mode=RunMode.CONFIRM,
        confirm=lambda _p: confirmed.__setitem__("value", True) or True,
    )
    assert result.status == TaskStatus.SUCCESS, result.message
    assert confirmed["value"]
    # 确认后弹窗才出现，仍被拦截：首个点击是 b 的关闭按钮
    assert abs(device.actions[0][1] - POPUPS["b"]["close"][0]) <= TOL
    assert device.violations == []


# ---------- T010(g)：禁点异常优先于门禁（坐标在禁区且有弹窗时先报禁区） ----------

def test_forbidden_region_takes_precedence_over_gate(tmp_path):
    cx, cy = ENTRY_POINTS["e0"]
    forbidden = [NormalizedRegion((cx - 30) / W, (cy - 30) / H, (cx + 30) / W, (cy + 30) / H)]
    # 弹窗一开始就在屏幕上；若门禁先跑会去关闭，禁点先跑则立即失败且无任何点击
    library, definitions, handler, recognizer, device, make_context = build_world(tmp_path)
    device.active_popup = "a"
    device.popup_remaining = 1
    sink = InjectSink(device, 0, "a", 1)
    context = make_context(sink=sink, forbidden=forbidden)
    result = WorkflowExecutor().run(library.resolve("main"), context)
    assert result.status == TaskStatus.FAILED and "禁区" in result.message
    assert device.actions == []
    assert sink.gated == []

# ---------- F2：action_gate 复用节点定位的最近帧，不重复截图 ----------

class _ScriptedClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


def _gate_executor(library, context):
    executor = WorkflowExecutor()
    executor._task = library.resolve("main")
    executor._context = context
    return executor


def test_gate_reuses_frame_newer_than_point(tmp_path):
    # stream 场景：_point 之后帧源已持续推来更新帧 -> gate 复用更新帧、不再 capture
    library, definitions, handler, recognizer, device, make_context = build_world(tmp_path)
    context = make_context()
    clock = _ScriptedClock()
    frame_source = OnDemandFrameSource(device, clock=clock)
    context.frame_source = frame_source
    context.screenshot()    # _point 定位帧（point_revision=rev1）
    clock.advance(0.03)
    frame_source.capture()  # 模拟 minicap 在 point 之后又推来更新帧（rev2）
    before = frame_source.stats().captures
    result = handler.action_gate(_gate_executor(library, context), node_id="c0", action_kind="tap")
    stats = frame_source.stats()
    assert result.allowed
    assert stats.captures == before   # 复用了比 point 新的帧，未再 capture
    assert stats.reuses >= 1


def test_gate_recaptures_when_no_frame_newer_than_point(tmp_path):
    # on-demand 场景：point 之后没有更新帧，gate 必须强制 capture，不漏掉间隙弹窗
    library, definitions, handler, recognizer, device, make_context = build_world(tmp_path)
    context = make_context()
    clock = _ScriptedClock()
    frame_source = OnDemandFrameSource(device, clock=clock)
    context.frame_source = frame_source
    context.screenshot()    # point 帧（rev1，screen_revision=rev1）
    before = frame_source.stats().captures
    handler.action_gate(_gate_executor(library, context), node_id="c0", action_kind="tap")
    stats = frame_source.stats()
    assert stats.captures == before + 1   # 无更新帧 -> 强制 capture


def test_gate_recaptures_when_cached_frame_is_stale(tmp_path):
    # 帧龄超过复用窗口：latest 内部即重新 capture
    library, definitions, handler, recognizer, device, make_context = build_world(tmp_path)
    context = make_context()
    clock = _ScriptedClock()
    frame_source = OnDemandFrameSource(device, clock=clock)
    context.frame_source = frame_source
    context.screenshot()    # t=0 point 帧
    clock.advance(ACTION_GATE_FRAME_MAX_AGE + 0.5)
    before = frame_source.stats().captures
    handler.action_gate(_gate_executor(library, context), node_id="c0", action_kind="tap")
    stats = frame_source.stats()
    assert stats.captures == before + 1
