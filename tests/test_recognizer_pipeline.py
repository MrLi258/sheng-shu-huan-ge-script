"""spec 007 US3 识别分级流水线黄金用例（T025）。

覆盖：
- 静止帧（FrameDiffer 判 idle）template_matches / ocr_runs 增量为 0；
- OCR 二级化：前置模板锚点不中时绝不调用 OCR；模板中且文字匹配才检出；
- all/any 锚点聚合与 priority 排序与改造前一致（回归）。
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from shengshu_bot.frame import FrameDiffer
from shengshu_bot.geometry import NormalizedRegion, PixelRegion
from shengshu_bot.orchestration.interrupts import (
    PopupDefinition,
    PopupRecognizer,
    load_interrupts,
)
from shengshu_bot.vision import TemplateSpec, VisionEngine, build_pixel_probe

W, H = 720, 1280


def black_screen():
    return np.zeros((H, W, 3), np.uint8)


class SpyOcr:
    """记录调用次数的 OCR 服务；默认返回不匹配的空结果。"""

    def __init__(self, text: str = "", confidence: float = 0.0):
        self.text = text
        self.confidence = confidence
        self.calls = 0

    def recognize(self, screen, region, preprocess=None):
        self.calls += 1
        return SimpleNamespace(text=self.text, confidence=self.confidence)


def _write_patch(tmp_path: Path, name: str, rng) -> tuple[Path, np.ndarray]:
    patch = rng.integers(0, 255, (30, 30, 3), np.uint8)
    path = tmp_path / name
    cv2.imwrite(str(path), patch)
    return path, patch


def _template_anchor(pid: str, index: int, path: Path, patch: np.ndarray,
                     cx: int, cy: int, size: int = 60, threshold: float = 0.92):
    region = NormalizedRegion((cx - size / 2) / W, (cy - size / 2) / H,
                              (cx + size / 2) / W, (cy + size / 2) / H)
    spec = TemplateSpec(f"{pid}:{index}", path, pid, region, threshold)
    return spec, build_pixel_probe(patch), region


def _ocr_anchor(cx: int, cy: int, w: int = 200, h: int = 60, pattern: str = "拍卖"):
    pixel_region = PixelRegion(cx, cy, w, h)
    ocr = SimpleNamespace(type="ocr", data={
        "region": pixel_region, "minimum_confidence": 0.8, "preprocess": {},
    })
    regex = SimpleNamespace(type="regex", data={"pattern": pattern})
    normalized = NormalizedRegion(cx / W, cy / H, (cx + w) / W, (cy + h) / H)
    return (ocr, regex, "accepted and matched"), None, normalized


def _paste(screen: np.ndarray, patch: np.ndarray, cx: int, cy: int):
    half = patch.shape[0] // 2
    screen[cy - half:cy - half + patch.shape[0],
           cx - half:cx - half + patch.shape[1]] = patch


# ---------- 静止帧：零模板匹配、零 OCR ----------

def test_idle_frame_skips_all_template_and_ocr():
    definitions = load_interrupts(Path("assets/interrupts"))
    assert definitions, "需要真实弹窗素材"
    recognizer = PopupRecognizer(VisionEngine())
    recognizer.ocr_service = SpyOcr(text="", confidence=0.0)
    differ = FrameDiffer()
    enabled = tuple(definitions)

    recognizer.detect(black_screen(), definitions, enabled, differ=differ)  # 首帧：非静止
    before_templates = recognizer.stats.template_matches
    before_ocr = recognizer.stats.ocr_runs

    found = recognizer.detect(black_screen(), definitions, enabled, differ=differ)  # 静止
    assert found == []
    assert recognizer.stats.idle_skips == 1
    assert recognizer.stats.template_matches == before_templates
    assert recognizer.stats.ocr_runs == before_ocr


def test_no_differ_keeps_legacy_behavior():
    """不传 differ（工作线程事件驱动检测/旧装配）时绝不做静止门控。"""
    definitions = load_interrupts(Path("assets/interrupts"))
    recognizer = PopupRecognizer(VisionEngine())
    recognizer.ocr_service = SpyOcr(text="", confidence=0.0)
    enabled = tuple(definitions)
    recognizer.detect(black_screen(), definitions, enabled)
    first_ocr = recognizer.stats.ocr_runs
    recognizer.detect(black_screen(), definitions, enabled)  # 同帧，但无 differ
    assert recognizer.stats.idle_skips == 0
    assert recognizer.stats.ocr_runs > first_ocr  # 仍然逐弹窗检测


# ---------- OCR 二级化 ----------

def _build_two_stage_popup(tmp_path, rng, pid="two-stage"):
    path, patch = _write_patch(tmp_path, f"{pid}-anchor.png", rng)
    template, probe, t_region = _template_anchor(pid, 0, path, patch, cx=305, cy=505)
    ocr_anchor, none_probe, o_region = _ocr_anchor(cx=260, cy=560, pattern="拍卖")
    definition = PopupDefinition(
        id=pid, priority=100, task="t", workflow="main", detection=template,
        poll_interval_seconds=0.01, stable_hits=1,
        anchors=(template, ocr_anchor), anchor_mode="all",
        uses_ocr=True, template_probes=(probe, none_probe),
        anchor_regions=(t_region, o_region),
    )
    return definition, patch


def test_ocr_second_stage_zero_ocr_when_template_absent(tmp_path):
    rng = np.random.default_rng(1)
    definition, _ = _build_two_stage_popup(tmp_path, rng)
    recognizer = PopupRecognizer(VisionEngine())
    spy = SpyOcr(text="拍卖", confidence=0.99)
    recognizer.ocr_service = spy

    found = recognizer.detect(black_screen(), {definition.id: definition}, (definition.id,),
                              differ=FrameDiffer())
    assert found == []
    assert spy.calls == 0
    assert recognizer.stats.ocr_runs == 0
    assert recognizer.stats.probe_rejects >= 1


def test_ocr_second_stage_detects_when_template_and_text_match(tmp_path):
    rng = np.random.default_rng(2)
    definition, patch = _build_two_stage_popup(tmp_path, rng)
    recognizer = PopupRecognizer(VisionEngine())
    recognizer.ocr_service = SpyOcr(text="今日拍卖已上架", confidence=0.99)

    screen = black_screen()
    _paste(screen, patch, 305, 505)
    found = recognizer.detect(screen, {definition.id: definition}, (definition.id,))
    assert [d.id for d, _ in found] == [definition.id]
    assert recognizer.ocr_service.calls == 1


def test_ocr_second_stage_template_but_wrong_text_not_detected(tmp_path):
    """同族弹窗底板一致、文字不同：模板命中但正则不匹配，不得误判为本弹窗。"""
    rng = np.random.default_rng(3)
    definition, patch = _build_two_stage_popup(tmp_path, rng)
    recognizer = PopupRecognizer(VisionEngine())
    recognizer.ocr_service = SpyOcr(text="背包已满", confidence=0.99)  # 不含"拍卖"

    screen = black_screen()
    _paste(screen, patch, 305, 505)
    found = recognizer.detect(screen, {definition.id: definition}, (definition.id,))
    assert found == []
    assert recognizer.ocr_service.calls == 1


# ---------- 分区帧差：弹窗所在区域没变化则跳过该弹窗 ----------

def test_region_frame_diff_skips_unchanged_popup(tmp_path):
    rng = np.random.default_rng(4)
    definition, patch = _build_two_stage_popup(tmp_path, rng)
    recognizer = PopupRecognizer(VisionEngine())
    spy = SpyOcr(text="拍卖", confidence=0.99)
    recognizer.ocr_service = spy
    differ = FrameDiffer()

    # 首帧：弹窗在屏幕上（非静止，全检），能检出
    screen = black_screen()
    _paste(screen, patch, 305, 505)
    first = recognizer.detect(screen, {definition.id: definition}, (definition.id,), differ=differ)
    assert [d.id for d, _ in first] == [definition.id]
    ocr_after_first = spy.calls
    # 第二帧：弹窗仍在（与上一帧相同）→ 该区域静止，整轮 idle 跳过
    assert recognizer.detect(screen, {definition.id: definition}, (definition.id,), differ=differ) == []
    assert spy.calls == ocr_after_first


def test_region_frame_diff_detects_change_outside_idle(tmp_path):
    """非静止但变化只发生在弹窗锚点区域之外时，该弹窗被分区帧差跳过（OCR 不跑）。"""
    rng = np.random.default_rng(5)
    definition, patch = _build_two_stage_popup(tmp_path, rng)
    recognizer = PopupRecognizer(VisionEngine())
    spy = SpyOcr(text="拍卖", confidence=0.99)
    recognizer.ocr_service = spy
    differ = FrameDiffer()

    base = black_screen()
    differ.update(base)  # 建立静止基线
    # 在远离弹窗锚点的位置制造足够大的变化（>3% 网格）使整帧非静止
    moved = base.copy()
    moved[900:1100, 400:700] = 255  # 右下区域，避开 (305,505) 模板与 (260,560) OCR 区
    found = recognizer.detect(moved, {definition.id: definition}, (definition.id,), differ=differ)
    assert found == []
    assert spy.calls == 0
    assert recognizer.stats.region_skips >= 1


# ---------- all/any 聚合与 priority 排序回归 ----------

def _plain_template_popup(tmp_path, rng, pid, anchors_spec, *, priority=100, mode="all"):
    anchors = []
    for index, (cx, cy) in enumerate(anchors_spec):
        path, patch = _write_patch(tmp_path, f"{pid}-{index}.png", rng)
        region = NormalizedRegion((cx - 30) / W, (cy - 30) / H, (cx + 30) / W, (cy + 30) / H)
        anchors.append(TemplateSpec(f"{pid}:{index}", path, pid, region, 0.92))
    return PopupDefinition(
        id=pid, priority=priority, task="t", workflow="main", detection=anchors[0],
        poll_interval_seconds=0.01, stable_hits=1, anchors=tuple(anchors),
        anchor_mode=mode,
    ), anchors_spec


def test_all_mode_requires_every_anchor(tmp_path):
    rng = np.random.default_rng(6)
    (p1, c1), (p2, c2) = (300, 400), (300, 800)
    definition, _ = _plain_template_popup(tmp_path, rng, "allp", [(p1, c1), (p2, c2)], mode="all")
    recognizer = PopupRecognizer(VisionEngine())

    only_first = black_screen()
    _paste(only_first, cv2.imread(str(tmp_path / "allp-0.png")), p1, c1)
    assert recognizer.detect(only_first, {definition.id: definition}, (definition.id,)) == []

    both = black_screen()
    _paste(both, cv2.imread(str(tmp_path / "allp-0.png")), p1, c1)
    _paste(both, cv2.imread(str(tmp_path / "allp-1.png")), p2, c2)
    assert [d.id for d, _ in recognizer.detect(both, {definition.id: definition}, (definition.id,))] == ["allp"]


def test_any_mode_detects_with_single_anchor(tmp_path):
    rng = np.random.default_rng(7)
    (p1, c1), (p2, c2) = (300, 400), (300, 800)
    definition, _ = _plain_template_popup(tmp_path, rng, "anyp", [(p1, c1), (p2, c2)],
                                          priority=100, mode="any")
    recognizer = PopupRecognizer(VisionEngine())
    screen = black_screen()
    _paste(screen, cv2.imread(str(tmp_path / "anyp-0.png")), p1, c1)
    assert [d.id for d, _ in recognizer.detect(screen, {definition.id: definition}, (definition.id,))] == ["anyp"]


def test_found_popups_sorted_by_priority_desc(tmp_path):
    rng = np.random.default_rng(8)
    low, _ = _plain_template_popup(tmp_path, rng, "low", [(120, 400)], priority=50)
    high, _ = _plain_template_popup(tmp_path, rng, "high", [(600, 400)], priority=100)
    definitions = {"low": low, "high": high}
    recognizer = PopupRecognizer(VisionEngine())
    screen = black_screen()
    _paste(screen, cv2.imread(str(tmp_path / "low-0.png")), 120, 400)
    _paste(screen, cv2.imread(str(tmp_path / "high-0.png")), 600, 400)
    found = recognizer.detect(screen, definitions, ("low", "high"))
    assert [d.id for d, _ in found] == ["high", "low"]


# ---------- 真实素材：已二级化的 OCR 弹窗（含新建 smelt-low-equip） ----------

REAL_TWO_STAGE_POPUPS = [
    ("auction-notice", "今日圣天城战拍卖已上架"),
    ("elf-equipment-full-notice", "您的精灵背包已满，请及时清理"),
    ("star-core-full-notice", "您的星核背包已满，请及时清理"),
    ("smelt-low-equip", "背包已满，是否一键熔炼低级装备"),
]


@pytest.mark.parametrize("popup_id,text", REAL_TWO_STAGE_POPUPS)
def test_real_two_stage_popups_template_gates_ocr(popup_id, text):
    definitions = load_interrupts(Path("assets/interrupts"))
    d = definitions[popup_id]
    assert d.uses_ocr and d.anchor_mode == "all"
    gate = next(a for a in d.anchors if not isinstance(a, tuple))

    recognizer = PopupRecognizer(VisionEngine())
    recognizer.ocr_service = SpyOcr(text=text, confidence=.99)

    # 模板不在场（黑帧）：不检出且零 OCR，即使 OCR 锚点在 yaml 中排在模板之前
    assert recognizer.detect(black_screen(), {popup_id: d}, (popup_id,)) == []
    assert recognizer.ocr_service.calls == 0

    # 贴入真实 gate 标题条：模板命中后才 OCR，文字匹配 -> 检出
    image = cv2.imread(str(gate.file))
    gh, gw = image.shape[:2]
    x1, y1, _, _ = gate.region.pixels(W, H)
    screen = black_screen()
    screen[y1:y1 + gh, x1:x1 + gw] = image
    found = recognizer.detect(screen, {popup_id: d}, (popup_id,))
    assert [p.id for p, _ in found] == [popup_id]
    assert recognizer.ocr_service.calls == 1


# ---------- 静止帧对"待确认候选"的维持检测（修复帧差门控 × stable_hits 漏检） ----------
# 背景：弹窗弹出后静止，FrameDiffer 第二拍起判 idle 整轮返回 []，observe 随即清空 hits，
# stable_hits>=2 永远凑不齐。修复：monitor 把"已命中未稳定"的候选作为 sustain_ids 传入，
# 静止帧对其做廉价维持（有模板 gate 只跑模板、零 OCR；纯 OCR 弹窗兜底跑 OCR），
# 其余弹窗才真跳过并计入 skipped（observe 对 skipped 保持计数不清零）。

def test_static_frame_sustains_gate_candidate_without_repeating_ocr(tmp_path):
    rng = np.random.default_rng(20)
    definition, patch = _build_two_stage_popup(tmp_path, rng, pid="sustain-gate")
    definition = replace(definition, stable_hits=2)
    recognizer = PopupRecognizer(VisionEngine())
    spy = SpyOcr(text="今日拍卖已上架", confidence=0.99)
    recognizer.ocr_service = spy
    differ = FrameDiffer()

    screen = black_screen()
    _paste(screen, patch, 305, 505)
    # 首帧（变化沿，全检）：模板+OCR 命中，OCR 仅 1 次
    found1, skipped1 = recognizer.detect_tracks(
        screen, {definition.id: definition}, (definition.id,),
        differ=differ, sustain_ids=())
    assert [d.id for d, _ in found1] == [definition.id]
    assert spy.calls == 1 and skipped1 == []

    # 第二拍静止、候选待稳定：模板 gate 维持命中即算在场，OCR 不重复
    found2, skipped2 = recognizer.detect_tracks(
        screen, {definition.id: definition}, (definition.id,),
        differ=differ, sustain_ids=(definition.id,))
    assert [d.id for d, _ in found2] == [definition.id]
    assert spy.calls == 1
    assert definition.id not in skipped2

    # 对照：同一静止帧但候选不在 sustain 集合 -> 整轮跳过并计入 skipped
    found3, skipped3 = recognizer.detect_tracks(
        screen, {definition.id: definition}, (definition.id,),
        differ=differ, sustain_ids=())
    assert found3 == [] and definition.id in skipped3
    assert spy.calls == 1  # 跳过路径零 OCR


def _pure_ocr_popup(pid: str = "pure-ocr", stable: int = 2):
    ocr_anchor, _none_probe, region = _ocr_anchor(cx=260, cy=560, pattern="拍卖")
    return PopupDefinition(
        id=pid, priority=100, task="t", workflow="main", detection=None,
        poll_interval_seconds=0.01, stable_hits=stable,
        anchors=(ocr_anchor,), anchor_mode="all",
        uses_ocr=True, template_probes=(None,), anchor_regions=(region,),
    )


def test_static_frame_sustains_pure_ocr_candidate_with_ocr_fallback():
    definition = _pure_ocr_popup()
    recognizer = PopupRecognizer(VisionEngine())
    spy = SpyOcr(text="今日拍卖已上架", confidence=0.99)
    recognizer.ocr_service = spy
    differ = FrameDiffer()
    screen = black_screen()

    found1, _ = recognizer.detect_tracks(
        screen, {definition.id: definition}, (definition.id,),
        differ=differ, sustain_ids=())
    assert [d.id for d, _ in found1] == [definition.id] and spy.calls == 1

    # 无模板 gate 的纯 OCR 弹窗：静止维持只能兜底再跑一次 OCR（正确性优先于省 OCR）
    found2, skipped2 = recognizer.detect_tracks(
        screen, {definition.id: definition}, (definition.id,),
        differ=differ, sustain_ids=(definition.id,))
    assert [d.id for d, _ in found2] == [definition.id] and spy.calls == 2
    assert definition.id not in skipped2


def test_detect_legacy_list_return_remains_backward_compatible(tmp_path):
    """工作线程/fast/复核仍调用 detect()，只拿 list，行为与门控默认（不维持）一致。"""
    rng = np.random.default_rng(21)
    definition, patch = _build_two_stage_popup(tmp_path, rng, pid="legacy-list")
    recognizer = PopupRecognizer(VisionEngine())
    recognizer.ocr_service = SpyOcr(text="今日拍卖已上架", confidence=0.99)
    differ = FrameDiffer()
    screen = black_screen()
    _paste(screen, patch, 305, 505)
    recognizer.detect(screen, {definition.id: definition}, (definition.id,), differ=differ)
    assert recognizer.detect(screen, {definition.id: definition}, (definition.id,), differ=differ) == []
