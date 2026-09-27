# -*- coding: utf-8 -*-
from types import SimpleNamespace

import numpy as np
import pytest

from shengshu_bot.geometry import PixelRegion
from shengshu_bot.ocr.service import OcrBox, RapidOcrService, FixedOcrService

SCREEN = np.zeros((1280, 720, 3), dtype=np.uint8)


class FakeEngine:
    def __init__(self, boxes, txts, scores):
        self.boxes, self.txts, self.scores = boxes, txts, scores

    def __call__(self, _img):
        return SimpleNamespace(boxes=self.boxes, txts=self.txts, scores=self.scores)


def make_service(boxes, txts, scores):
    fake = FakeEngine(boxes, txts, scores)
    return RapidOcrService(engine_factory=lambda _cp: fake)


def test_box_coordinate_scale_and_offset():
    # 该框坐标位于 scale2 放大后的 output 坐标系
    box = np.array([[40, 30], [80, 30], [80, 50], [40, 50]], dtype=np.float32)
    svc = make_service([box], ["领取"], [0.97])
    out = svc.detect_boxes(SCREEN, PixelRegion(10, 20, 200, 100),
                           {"grayscale": True, "scale": 2}, min_confidence=0.8)
    assert len(out) == 1
    hit = out[0]
    # /2 还原到 crop：x 20..40, y 15..25；+region(10,20) → 整屏
    assert hit.bounds == (30, 35, 50, 45)
    assert hit.text == "领取"
    assert hit.confidence == pytest.approx(0.97)


def test_confidence_filter():
    boxes = [np.array([[0, 0], [10, 0], [10, 10], [0, 10]], dtype=np.float32),
             np.array([[20, 0], [30, 0], [30, 10], [20, 10]], dtype=np.float32)]
    svc = make_service(boxes, ["a", "b"], [0.95, 0.5])
    out = svc.detect_boxes(SCREEN, PixelRegion(0, 0, 200, 100), {"scale": 2}, 0.8)
    assert [b.text for b in out] == ["a"]


def test_no_boxes_returns_empty():
    svc = make_service(None, None, None)
    assert svc.detect_boxes(SCREEN, None, {"scale": 2}) == []


def test_scale1_keeps_coordinates():
    box = np.array([[40, 30], [80, 30], [80, 50], [40, 50]], dtype=np.float32)
    svc = make_service([box], ["x"], [0.9])
    out = svc.detect_boxes(SCREEN, PixelRegion(10, 20, 200, 100), {"scale": 1}, 0.0)
    assert out[0].bounds == (50, 50, 90, 70)


def test_fullscreen_region_none():
    box = np.array([[40, 30], [80, 30], [80, 50], [40, 50]], dtype=np.float32)
    svc = make_service([box], ["x"], [0.9])
    out = svc.detect_boxes(SCREEN, None, {"scale": 2}, 0.0)
    assert out[0].bounds == (20, 15, 40, 25)


def test_fixed_service_boxes():
    boxes = [OcrBox((1, 2, 3, 4), "t", 0.9)]
    svc = FixedOcrService(boxes=boxes)
    assert svc.detect_boxes(SCREEN) == boxes
    assert svc.detect_boxes(SCREEN) == []
