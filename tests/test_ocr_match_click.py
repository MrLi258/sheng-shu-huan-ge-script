# -*- coding: utf-8 -*-
from pathlib import Path

import numpy as np

from shengshu_bot.device import FakeDevice
from shengshu_bot.ocr.service import OcrBox, OcrResult
from shengshu_bot.runtime import RunMode, TaskContext, TaskStatus
from shengshu_bot.vision import VisionEngine
from shengshu_bot.workflow import TaskDefinitionLoader
from shengshu_bot.workflow.executor import WorkflowExecutor


def write_recipe(root: Path, pattern: str) -> None:
    directory = root / "ocr"; directory.mkdir(exist_ok=True)
    yaml_pattern = pattern.replace("'", "''")
    (directory / "find-text.yaml").write_text(f"""schema_version: 2
id: find-text
name: 找字
screen: {{width: 720, height: 1280}}
variables:
  raw: {{type: string, default: ""}}
  confidence: {{type: float, default: 0.0}}
  accepted: {{type: boolean, default: false}}
  matched: {{type: boolean, default: false}}
templates: {{}}
workflows:
  main:
    steps:
      - {{id: read, type: ocr, output: raw, confidence_output: confidence, accepted_output: accepted, minimum_confidence: 0.8, preprocess: {{grayscale: true, scale: 2}}}}
      - {{id: check, type: regex, input: raw, pattern: '{yaml_pattern}', matched_output: matched, groups: {{}}}}
""", encoding="utf-8")


def task_raw(forbidden: bool = False, cross_frame: bool = False) -> dict:
    raw = {
        "schema_version": 2, "id": "demo", "name": "演示",
        "screen": {"width": 720, "height": 1280},
        "variables": {
            "hit": {"type": "match", "default": None},
            "matched": {"type": "boolean", "default": False},
        },
        "templates": {},
        "workflows": {"main": {"steps": [
            {"id": "find", "type": "ocr-search",
             "search_region": {"x": 0, "y": 600, "width": 720, "height": 400},
             "recipe": "find-text", "output": "hit", "matched_output": "matched",
             "selection": {"order": "top-to-bottom", "index": 0}},
        ]}},
    }
    steps = raw["workflows"]["main"]["steps"]
    if cross_frame:
        # 一个固定 OCR 节点：仅用于产生新的一帧，模拟 ocr-search 与 click 之间经过其他步骤
        raw["variables"].update({
            "raw2": {"type": "string", "default": ""},
            "conf2": {"type": "float", "default": 0.0},
            "acc2": {"type": "boolean", "default": False},
        })
        steps.append({"id": "refresh", "type": "ocr",
                      "region": {"x": 0, "y": 0, "width": 40, "height": 40},
                      "output": "raw2", "confidence_output": "conf2", "accepted_output": "acc2"})
    steps.append({"id": "tap", "type": "click", "target": {"variable": "hit"}})
    if forbidden:
        raw["forbidden_regions"] = [{"x": 0, "y": 650, "width": 720, "height": 150}]
    return raw


class ScriptedOcr:
    def __init__(self, batches): self.batches = list(batches)
    def recognize(self, *a, **k): return OcrResult("", 0.0)
    def detect_boxes(self, screen, region=None, preprocess=None, min_confidence=0.0):
        return self.batches.pop(0) if self.batches else []


def make_context(ocr, mode=RunMode.EXECUTE) -> TaskContext:
    image = np.zeros((1280, 720, 3), np.uint8)
    return TaskContext(FakeDevice([image]), VisionEngine(), mode, 720, 1280, .01, [],
                       Path("screenshots/failures"), ocr_service=ocr)


def load(tmp_path, forbidden=False, cross_frame=False):
    write_recipe(tmp_path, "领取")
    return TaskDefinitionLoader().load_raw(task_raw(forbidden, cross_frame), tmp_path)


def test_same_frame_taps_directly(tmp_path):
    # ocr-search 与 click 同帧：跳过复核，直接用当前帧坐标点击
    box = OcrBox((30, 700, 50, 730), "领取", 0.97)
    ctx = make_context(ScriptedOcr([[box]]))
    assert WorkflowExecutor().run(load(tmp_path), ctx).status == TaskStatus.SUCCESS
    assert ("tap", 40, 715) in ctx.device.actions


def test_cross_frame_recheck_hit_taps_center(tmp_path):
    box = OcrBox((30, 700, 50, 730), "领取", 0.97)
    ctx = make_context(ScriptedOcr([[box], [box]]))
    assert WorkflowExecutor().run(load(tmp_path, cross_frame=True), ctx).status == TaskStatus.SUCCESS
    assert ("tap", 40, 715) in ctx.device.actions


def test_cross_frame_recheck_missing_fails(tmp_path):
    box = OcrBox((30, 700, 50, 730), "领取", 0.97)
    ctx = make_context(ScriptedOcr([[box], []]))
    assert WorkflowExecutor().run(load(tmp_path, cross_frame=True), ctx).status == TaskStatus.FAILED
    assert ctx.device.actions == []


def test_forbidden_center_blocks_tap(tmp_path):
    box = OcrBox((30, 700, 50, 730), "领取", 0.97)
    ctx = make_context(ScriptedOcr([[box]]))
    assert WorkflowExecutor().run(load(tmp_path, forbidden=True), ctx).status == TaskStatus.FAILED
    assert ctx.device.actions == []


def test_dry_run_does_not_tap(tmp_path):
    box = OcrBox((30, 700, 50, 730), "领取", 0.97)
    ctx = make_context(ScriptedOcr([[box]]), mode=RunMode.DRY_RUN)
    assert WorkflowExecutor().run(load(tmp_path), ctx).status == TaskStatus.SUCCESS
    assert ctx.device.actions == []
