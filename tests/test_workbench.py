from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from shengshu_bot.config import AppConfig
from shengshu_bot.runtime import RunMode
from shengshu_bot.workbench.server import create_app

from shengshu_bot.workbench.documents import ConflictError, TaskDocumentService
from shengshu_bot.workflow import NodeTypeRegistry, TaskDefinitionLoader


def task_yaml(task_id: str = "demo") -> str:
    return yaml.safe_dump({
        "schema_version": 2, "id": task_id, "name": "演示", "screen": {"width": 720, "height": 1280},
        "variables": {"ready": {"type": "boolean", "default": False}}, "templates": {},
        "workflows": {"main": {"steps": [{"id": "branch", "type": "if", "condition": "ready",
            "then": [{"id": "done", "type": "return", "value": {"status": "completed"}}],
            "else": [{"id": "skip", "type": "noop"}]}]}},
    }, allow_unicode=True, sort_keys=False)


def test_every_runtime_node_has_complete_descriptor():
    registry = NodeTypeRegistry()
    expected = {"set", "ocr", "regex", "match", "ocr-search", "click", "input-text", "swipe", "sleep", "assert", "wait-until",
                "if", "while", "for-each-match", "break", "continue", "call-workflow", "call", "return", "fail", "noop"}
    assert {item.type for item in registry.list()} == expected
    for node in registry.public():
        assert node["label"] and node["description"]
        for field in node["fields"]:
            assert "required" in field and "has_default" in field
            if not field["required"] and field["has_default"]:
                assert "default" in field


def test_document_roundtrip_conflict_and_layout_cleanup(tmp_path: Path):
    root = tmp_path / "tasks" / "demo"; root.mkdir(parents=True)
    (root / "task.yaml").write_text(task_yaml(), encoding="utf-8")
    (root / "task.workflow.json").write_text(json.dumps({"nodes": {"done": {"x": 1}, "gone": {"x": 2}}}), encoding="utf-8")
    service = TaskDocumentService(tmp_path / "tasks")
    document = service.load("demo")
    assert set(document.layout["nodes"]) == {"done"}
    preview = service.preview("demo", document.revision, document.yaml_text)
    assert preview.diff == ""
    saved = service.commit("demo", document.revision, document.yaml_text, document.layout)
    TaskDefinitionLoader().load(root)
    assert saved.revision == document.revision
    with pytest.raises(ConflictError):
        service.preview("demo", "sha256:stale", document.yaml_text)
    assert any((root / ".history").glob("*/task.yaml"))


def test_static_task_variable_survives_commit_temp_validation(tmp_path: Path):
    service = TaskDocumentService(tmp_path / "tasks")
    document = service.create("demo", "演示")
    raw = document.raw
    raw["variables"]["remaining"] = {"type": "string", "static": True}
    saved = service.commit("demo", document.revision, yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), document.layout)
    assert saved.raw["variables"]["remaining"]["static"] is True


def test_create_and_duplicate_task(tmp_path: Path):
    service = TaskDocumentService(tmp_path / "tasks")
    created = service.create("first-task", "第一个任务")
    assert created.raw["workflows"]["main"]["steps"] == []
    copied = service.duplicate("first-task", "second-task", "第二个任务")
    assert copied.raw["id"] == "second-task"

def test_workbench_api_token_catalog_and_task(tmp_path: Path):
    task_root = tmp_path / "tasks" / "demo"
    task_root.mkdir(parents=True)
    (task_root / "task.yaml").write_text(task_yaml(), encoding="utf-8")
    config = AppConfig("fake", "adb", 720, 1280, "game", None, RunMode.CONFIRM, .5, .86,
        tmp_path / "tasks", tmp_path / "logs", tmp_path / "failures", [], automation_path=tmp_path / "automation.yaml",
        scenes_path=tmp_path / "scenes", interrupts_path=tmp_path / "interrupts")
    client = TestClient(create_app(config, token="secret"))
    assert client.get("/api/v1/tasks").status_code == 401
    headers = {"X-Workbench-Token": "secret"}
    assert client.get("/api/v1/tasks", headers=headers).json()[0]["id"] == "demo"
    nodes = client.get("/api/v1/catalog/nodes", headers=headers).json()
    assert any(item["type"] == "wait-until" for item in nodes)
    document = client.get("/api/v1/tasks/demo", headers=headers).json()
    response = client.post("/api/v1/tasks/demo/validate", headers=headers,
        json={"source_revision": document["revision"], "yaml_text": document["yaml_text"]})
    assert response.status_code == 200 and response.json()["valid"] is True, response.text



def test_layout_appearance_roundtrip_and_invalid_values(tmp_path: Path):
    service = TaskDocumentService(tmp_path / "tasks")
    doc = service.create("appearance", "配色测试")
    layout = {"categoryColors": {"控制": "#D8BD7A"}, "nodes": {}}
    saved = service.commit(doc.task_id, doc.revision, doc.yaml_text, layout)
    assert saved.layout["categoryColors"] == layout["categoryColors"]
    assert saved.raw == doc.raw
    invalid = [
        {"categoryColors": {"控制": "red"}},
        {"nodes": {"n": {"detailsCollapsed": "false"}}},
        {"nodes": {"n": {"structureCollapsed": 1}}},
        {"nodes": {"n": {"collapsedBranches": ["unknown"]}}},
        {"nodes": {"n": {"color": "javascript:bad"}}},
    ]
    for value in invalid:
        with pytest.raises(ValueError):
            service.commit(saved.task_id, saved.revision, saved.yaml_text, value)
    assert service.load(saved.task_id).raw == saved.raw
