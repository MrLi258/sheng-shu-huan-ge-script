"""spec 007 US2 多点比色探针（PixelProbe）测试，对应 T016。"""
from pathlib import Path
import time

import numpy as np
import pytest

from shengshu_bot.orchestration.interrupts import load_interrupts
from shengshu_bot.vision import PixelProbe, VisionError, build_pixel_probe, load_pixel_probe

W, H = 720, 1280


def _screen():
    return np.zeros((H, W, 3), np.uint8)


def test_probe_passes_when_template_present():
    rng = np.random.default_rng(7)
    template = rng.integers(0, 180, (24, 24, 3), np.uint8)
    probe = build_pixel_probe(template)
    assert not probe.disabled and 5 <= len(probe.points) <= 8
    screen = _screen()
    x, y = 100, 200
    screen[y:y + 24, x:x + 24] = template
    assert probe.passes(screen, (x, y, x + 24, y + 24))


def test_probe_rejects_plain_background():
    rng = np.random.default_rng(11)
    template = rng.integers(0, 180, (24, 24, 3), np.uint8)
    probe = build_pixel_probe(template)
    # 纯白底：模板取样色（<180）全部缺失；纯黑底也不可能同时满足多点颜色
    white = np.full((H, W, 3), 255, np.uint8)
    assert not probe.passes(white, (100, 200, 124, 224))
    black = np.zeros((H, W, 3), np.uint8)
    assert not probe.passes(black, (100, 200, 124, 224))


def test_probe_extraction_is_deterministic():
    rng = np.random.default_rng(21)
    template = rng.integers(0, 255, (30, 26, 3), np.uint8)
    a = build_pixel_probe(template)
    b = build_pixel_probe(template)
    assert a.points == b.points
    # 每个点坐标落在模板内，且携带 BGR 与容差
    for dx, dy, bgr, tolerance in a.points:
        assert 0 <= dx < 26 and 0 <= dy < 30
        assert len(bgr) == 3 and tolerance == a.tolerance


def test_tiny_template_degenerates_to_always_pass():
    probe = build_pixel_probe(np.zeros((2, 2, 3), np.uint8))
    assert probe.disabled
    assert probe.passes(_screen(), (0, 0, 2, 2))
    # 3x3 / 4x4 不内缩也不报错
    for size in (3, 4):
        small = np.full((size, size, 3), 100, np.uint8)
        p = build_pixel_probe(small)
        assert p.passes(np.full((H, W, 3), 100, np.uint8), (0, 0, size, size))


def test_probe_empty_region_is_rejected():
    probe = build_pixel_probe(np.random.default_rng(3).integers(0, 255, (10, 10, 3), np.uint8))
    assert not probe.passes(_screen(), (W + 50, 0, W + 60, 10))


def test_load_probe_missing_file_raises():
    with pytest.raises(VisionError):
        load_pixel_probe(Path("does-not-exist.png"))


def test_all_real_popup_anchor_probes_build_and_run_under_budget():
    definitions = load_interrupts(Path("assets/interrupts"))
    assert definitions
    probes = []
    for definition in definitions.values():
        assert len(definition.template_probes) == len(definition.anchors)
        assert len(definition.anchor_regions) == len(definition.anchors)
        for probe, region, anchor in zip(definition.template_probes, definition.anchor_regions, definition.anchors):
            if isinstance(anchor, tuple):
                # OCR 锚点不建探针，但要有 region 供帧差分区
                assert probe is None and region is not None
            else:
                assert probe is not None and region is not None
                probes.append((probe, region))
    # 磁盘上允许存在未被 interrupt.yaml 引用的备用图，但被引用的模板锚点必须都有探针
    anchor_pngs = list(Path("assets/interrupts").glob("*/anchors/*.png"))
    assert len(probes) >= 20 and len(probes) <= len(anchor_pngs)

    rng = np.random.default_rng(99)
    screen = rng.integers(0, 255, (H, W, 3), np.uint8)
    rounds = 20
    started = time.perf_counter()
    for _ in range(rounds):
        for probe, region in probes:
            probe.passes(screen, region.pixels(W, H))
    per_round_ms = (time.perf_counter() - started) / rounds * 1000
    assert per_round_ms < 5.0, f"全量探针单轮 {per_round_ms:.2f}ms 超过 5ms 预算"


def test_probe_tolerates_removed_isolated_speckle():
    """孤立 1 像素高对比杂色不进探针；同画面去掉该杂色（抗锯齿/文案变化）仍放行。"""
    bg = (213, 222, 223)
    template = np.full((24, 24, 3), bg, np.uint8)
    template[5, 7] = (25, 0, 211)  # 孤立红色杂色（不成簇）
    probe = build_pixel_probe(template)
    screen = _screen()
    x, y = 100, 200
    screen[y:y + 24, x:x + 24] = np.full((24, 24, 3), bg, np.uint8)  # 背景在、杂色消失
    assert probe.passes(screen, (x, y, x + 24, y + 24))


def test_probe_tolerates_one_feature_color_change():
    """探针含 1 块随文案变化的特征色、其余为稳定背景；特征色消失时比例判定仍放行（smelt 场景）。"""
    bg = (213, 222, 223)
    template = np.full((24, 24, 3), bg, np.uint8)
    template[10:13, 10:13] = (25, 0, 211)  # 成簇红色（旧文案文字色）
    probe = build_pixel_probe(template)
    screen = _screen()
    x, y = 100, 200
    screen[y:y + 24, x:x + 24] = np.full((24, 24, 3), bg, np.uint8)  # 背景在、红色块消失
    assert probe.passes(screen, (x, y, x + 24, y + 24))


def test_probe_still_rejects_when_background_absent():
    """比例判定不放纵：弹窗背景整体不在场（另一画面）时仍拒绝，粗筛保持有效。"""
    bg = (213, 222, 223)
    template = np.full((24, 24, 3), bg, np.uint8)
    template[10:13, 10:13] = (25, 0, 211)
    probe = build_pixel_probe(template)
    other = np.full((H, W, 3), (40, 60, 90), np.uint8)  # 背景与特征色都不在
    assert not probe.passes(other, (100, 200, 124, 224))
