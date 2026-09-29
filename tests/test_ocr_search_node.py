# -*- coding: utf-8 -*-
from pathlib import Path

import numpy as np
import pytest

from shengshu_bot.device import FakeDevice
from shengshu_bot.ocr.service import OcrBox, OcrResult
from shengshu_bot.runtime import RunMode, TaskContext, TaskStatus
from shengshu_bot.vision import VisionEngine, MatchResult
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


def base_raw() -> dict:
    return {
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
             "selection": {"order": "top-to-bottom", "index": 0},
             "retry": {"max_retries": 3, "interval_seconds": 0.05}},
        ]}},
    }


def make_context(ocr) -> TaskContext:
    image = np.zeros((1280, 720, 3), np.uint8)
    return TaskContext(FakeDevice([image]), VisionEngine(), RunMode.EXECUTE, 720, 1280, .01, [],
                       Path("screenshots/failures"), ocr_service=ocr)


def load(tmp_path, raw, pattern):
    write_recipe(tmp_path, pattern)
    return TaskDefinitionLoader().load_raw(raw, tmp_path)


def test_hit_returns_aligned_ocr_match(tmp_path):
    from shengshu_bot.ocr.service import FixedOcrService
    box = OcrBox((30, 700, 50, 730), "领取", 0.97)
    task = load(tmp_path, base_raw(), "领取")
    ctx = make_context(FixedOcrService(boxes=[box]))
    assert WorkflowExecutor().run(task, ctx).status == TaskStatus.SUCCESS
    hit = ctx.variables.get("hit")
    assert isinstance(hit, MatchResult)
    assert hit.bounds == (30, 700, 50, 730)
    assert hit.source == "ocr" and hit.state == "ocr" and hit.template_name == "find-text"
    assert ctx.variables.get("matched") is True


def test_no_hit_outputs_null_without_action(tmp_path):
    from shengshu_bot.ocr.service import FixedOcrService
    box = OcrBox((30, 700, 50, 730), "关闭", 0.97)
    task = load(tmp_path, base_raw(), "领取")
    ctx = make_context(FixedOcrService(boxes=[box]))
    assert WorkflowExecutor().run(task, ctx).status == TaskStatus.SUCCESS
    assert ctx.variables.get("hit") is None
    assert ctx.variables.get("matched") is False
    assert ctx.device.actions == []


def test_multiple_hits_selects_index_after_sort(tmp_path):
    from shengshu_bot.ocr.service import FixedOcrService
    boxes = [OcrBox((30, 900, 50, 930), "领取", 0.95),
             OcrBox((30, 700, 50, 730), "领取", 0.99)]
    raw = base_raw()
    raw["workflows"]["main"]["steps"][0]["selection"] = {"order": "top-to-bottom", "index": 1}
    task = load(tmp_path, raw, "领取")
    ctx = make_context(FixedOcrService(boxes=boxes))
    WorkflowExecutor().run(task, ctx)
    # top-to-bottom：y 小的在前(index0=700)，index1=900
    assert ctx.variables.get("hit").bounds == (30, 900, 50, 930)


def test_match_list_returns_all(tmp_path):
    from shengshu_bot.ocr.service import FixedOcrService
    raw = base_raw()
    raw["variables"]["hit"] = {"type": "match-list", "default": []}
    boxes = [OcrBox((30, 700, 50, 730), "领取", 0.9),
             OcrBox((30, 900, 50, 930), "领取", 0.9)]
    task = load(tmp_path, raw, "领取")
    ctx = make_context(FixedOcrService(boxes=boxes))
    WorkflowExecutor().run(task, ctx)
    hits = ctx.variables.get("hit")
    assert isinstance(hits, tuple) and len(hits) == 2
    assert ctx.variables.get("matched") is True


def test_named_group_extracted_and_default(tmp_path):
    from shengshu_bot.ocr.service import FixedOcrService
    raw = base_raw()
    raw["variables"]["amount"] = {"type": "string", "default": "0"}
    node = raw["workflows"]["main"]["steps"][0]
    node["groups"] = {"amount": {"output": "amount", "default": "0"}}
    # 命中数字
    task = load(tmp_path, raw, r"(?P<amount>\d+)")
    ctx = make_context(FixedOcrService(boxes=[OcrBox((30, 700, 80, 730), "88", .97)]))
    WorkflowExecutor().run(task, ctx)
    assert ctx.variables.get("amount") == "88"
    # 不匹配 → default
    ctx2 = make_context(FixedOcrService(boxes=[OcrBox((30, 700, 80, 730), "领取", .97)]))
    WorkflowExecutor().run(task, ctx2)
    assert ctx2.variables.get("amount") == "0"


class ScriptedOcr:
    def __init__(self, batches): self.batches = list(batches)
    def recognize(self, *a, **k): return OcrResult("", 0.0)
    def detect_boxes(self, screen, region=None, preprocess=None, min_confidence=0.0):
        return self.batches.pop(0) if self.batches else []


def test_retry_then_hit(tmp_path):
    box = OcrBox((30, 700, 50, 730), "领取", 0.97)
    task = load(tmp_path, base_raw(), "领取")
    ctx = make_context(ScriptedOcr([[], [box]]))
    assert WorkflowExecutor().run(task, ctx).status == TaskStatus.SUCCESS
    assert ctx.variables.get("hit").bounds == (30, 700, 50, 730)


def test_loader_rejects_unknown_recipe(tmp_path):
    raw = base_raw()
    raw["workflows"]["main"]["steps"][0]["recipe"] = "missing"
    with pytest.raises(Exception, match="未知 OCR 配方"):
        load(tmp_path, raw, "领取")
