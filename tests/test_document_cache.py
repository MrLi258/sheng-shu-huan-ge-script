import time
from pathlib import Path
from types import SimpleNamespace

from shengshu_bot.workbench.documents import TaskDocumentService


def _config(tmp: Path):
    tasks = tmp / "tasks"
    scenes = tmp / "scenes"
    interrupts = tmp / "interrupts"
    for directory in (tasks, scenes, interrupts):
        directory.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(tasks_path=tasks, scenes_path=scenes, interrupts_path=interrupts)


TASK_YAML = """schema_version: 2
id: demo
name: {name}
screen:
  width: 720
  height: 1280
variables: {{}}
templates: {{}}
workflows:
  main:
    steps: []
"""


def _write_task(tasks: Path, name: str) -> Path:
    root = tasks / "demo"
    root.mkdir(exist_ok=True)
    (root / "task.yaml").write_text(TASK_YAML.format(name=name), encoding="utf-8")
    return root


def test_list_tasks_caches_and_invalidates(tmp_path):
    cfg = _config(tmp_path)
    svc = TaskDocumentService(cfg.tasks_path, cfg)
    _write_task(cfg.tasks_path, "原名")
    first = svc.list_tasks()
    assert first[0]["name"] == "原名"
    assert svc._list_cache["tasks"][1] is first  # 结果已写入缓存
    assert svc.list_tasks() is first             # 未改动：命中同一对象
    time.sleep(0.01)
    _write_task(cfg.tasks_path, "新名")
    # 外部直接改动：正常写路径会主动失效签名缓存
    svc.invalidate_catalog_cache()
    assert svc.list_tasks()[0]["name"] == "新名"


def test_list_tasks_ttl_fallback(tmp_path):
    # 不主动失效时，外部改动最迟在 TTL 过期后被感知
    cfg = _config(tmp_path)
    svc = TaskDocumentService(cfg.tasks_path, cfg)
    svc._sig_cache._ttl = 0.05
    _write_task(cfg.tasks_path, "原名")
    assert svc.list_tasks()[0]["name"] == "原名"
    time.sleep(0.01)
    _write_task(cfg.tasks_path, "新名")
    assert svc.list_tasks()[0]["name"] == "原名"  # TTL 内仍是旧结果
    time.sleep(0.08)
    assert svc.list_tasks()[0]["name"] == "新名"  # TTL 过期后重新计算


def test_cached_definition_reuses_object(tmp_path):
    cfg = _config(tmp_path)
    svc = TaskDocumentService(cfg.tasks_path, cfg)
    path = _write_task(cfg.tasks_path, "演示") / "task.yaml"
    first = svc._cached_definition(path)
    assert svc._cached_definition(path) is first


def test_load_reflects_change(tmp_path):
    cfg = _config(tmp_path)
    svc = TaskDocumentService(cfg.tasks_path, cfg)
    _write_task(cfg.tasks_path, "原名")
    doc1 = svc.load("demo")
    assert doc1.raw["name"] == "原名"
    time.sleep(0.01)
    _write_task(cfg.tasks_path, "新名")
    doc2 = svc.load("demo")
    assert doc2 is not doc1
    assert doc2.raw["name"] == "新名"
