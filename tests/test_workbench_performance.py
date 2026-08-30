from __future__ import annotations

import time
from pathlib import Path

import yaml

from shengshu_bot.workbench.documents import TaskDocumentService


def test_four_hundred_line_task_loads_under_two_seconds(tmp_path: Path):
    root = tmp_path / "tasks" / "large-task"
    root.mkdir(parents=True)
    raw = {
        "schema_version": 2, "id": "large-task", "name": "大型任务",
        "screen": {"width": 720, "height": 1280}, "variables": {}, "templates": {},
        "workflows": {"main": {"steps": [
            {"id": f"node-{index}", "type": "noop"} for index in range(220)
        ]}},
    }
    path = root / "task.yaml"
    path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    assert len(path.read_text(encoding="utf-8").splitlines()) >= 400
    started = time.perf_counter()
    document = TaskDocumentService(tmp_path / "tasks").load("large-task")
    elapsed = time.perf_counter() - started
    assert len(document.raw["workflows"]["main"]["steps"]) == 220
    assert elapsed < 2.0
