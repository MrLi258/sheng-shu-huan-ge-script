from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import tempfile
import io
from threading import RLock
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from ruamel.yaml import YAML

from ..workflow import TaskDefinitionLoader, TaskValidationError

_TASK_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class ConflictError(RuntimeError):
    pass


@dataclass(frozen=True)
class TaskDocument:
    task_id: str
    revision: str
    yaml_text: str
    raw: dict[str, Any]
    layout: dict[str, Any]


@dataclass(frozen=True)
class TaskPreview:
    task_id: str
    revision: str
    yaml_text: str
    diff: str


def revision(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def preserve_comments(current: str, proposed: str) -> str:
    """按节点 ID 合并，保留原 YAML 注释；任务业务内容仍完全来自新草稿。"""
    parser=YAML();original=parser.load(current);incoming=yaml.safe_load(proposed)
    if isinstance(incoming,dict) and isinstance(incoming.get("variables"),dict):
        for definition in incoming["variables"].values():
            if isinstance(definition,dict) and definition.get("type")=="float" and type(definition.get("default")) is int:
                definition["default"]=float(definition["default"])
    def merge(old,new):
        if isinstance(old,dict) and isinstance(new,dict):
            for key in list(old):
                if key not in new:del old[key]
            for key,value in new.items():old[key]=merge(old.get(key),value)
            return old
        if isinstance(old,list) and isinstance(new,list):
            by_id={x["id"]:x for x in old if isinstance(x,dict) and "id" in x}
            result=[merge(by_id.get(x.get("id")) if isinstance(x,dict) and "id" in x else (old[i] if i<len(old) else None),x) for i,x in enumerate(new)]
            old[:]=result;return old
        return new
    output=io.StringIO();parser.dump(merge(original,incoming),output);return output.getvalue()


class TaskDocumentService:
    def __init__(self, tasks_root: Path):
        self.tasks_root = tasks_root.resolve()
        self._write_lock = RLock()

    def _root(self, task_id: str) -> Path:
        if not _TASK_ID.fullmatch(task_id):
            raise ValueError("任务 ID 必须使用小写字母、数字和连字符")
        root = (self.tasks_root / task_id).resolve()
        try:
            root.relative_to(self.tasks_root)
        except ValueError as exc:
            raise ValueError("任务路径越界") from exc
        return root

    def list_tasks(self) -> list[dict[str, Any]]:
        output = []
        if not self.tasks_root.exists():
            return output
        for path in sorted(self.tasks_root.glob("*/task.yaml")):
            try:
                raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
                output.append({"id": path.parent.name, "name": str(raw.get("name") or path.parent.name)})
            except (OSError, yaml.YAMLError, AttributeError):
                output.append({"id": path.parent.name, "name": path.parent.name, "invalid": True})
        return output

    def load(self, task_id: str) -> TaskDocument:
        root = self._root(task_id)
        path = root / "task.yaml"
        text = path.read_text(encoding="utf-8")
        raw = yaml.safe_load(text) or {}
        TaskDefinitionLoader().load(root)
        layout_path = root / "task.workflow.json"
        layout = {}
        if layout_path.is_file():
            try:
                layout = json.loads(layout_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                layout = {}
        if not isinstance(layout,dict):layout={}
        live_ids = set()
        def visit(items):
            for item in items or []:
                live_ids.add(str(item.get("id", "")))
                for key in ("then", "else", "body"):
                    visit(item.get(key))
        for workflow in (raw.get("workflows") or {}).values():
            visit((workflow or {}).get("steps"))
        if isinstance(layout.get("nodes"), dict):
            layout["nodes"] = {key: value for key, value in layout["nodes"].items() if key in live_ids}
        layout["source_revision"] = revision(text)
        return TaskDocument(task_id, revision(text), text, raw, layout)

    def create(self, task_id: str, name: str) -> TaskDocument:
        root = self._root(task_id)
        if root.exists():
            raise ConflictError(f"任务已存在: {task_id}")
        root.mkdir(parents=True)
        text = yaml.safe_dump({"schema_version": 2, "id": task_id, "name": name.strip() or task_id,
            "screen": {"width": 720, "height": 1280}, "variables": {}, "templates": {},
            "workflows": {"main": {"steps": []}}}, allow_unicode=True, sort_keys=False)
        (root / "task.yaml").write_text(text, encoding="utf-8")
        return self.load(task_id)

    def duplicate(self, source_id: str, target_id: str, name: str) -> TaskDocument:
        source = self._root(source_id)
        target = self._root(target_id)
        if target.exists():
            raise ConflictError(f"任务已存在: {target_id}")
        for entry in source.rglob("*"):
            try:entry.resolve().relative_to(source)
            except ValueError as exc:raise ValueError("任务包含越界链接，拒绝复制") from exc
        shutil.copytree(source, target, ignore=shutil.ignore_patterns(".history"))
        path = target / "task.yaml"
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        raw["id"], raw["name"] = target_id, name.strip() or target_id
        path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
        layout = target / "task.workflow.json"
        if layout.exists():
            layout.unlink()
        return self.load(target_id)

    def _validate(self, root: Path, yaml_text: str) -> None:
        raw = yaml.safe_load(yaml_text)
        if not isinstance(raw, dict):
            raise TaskValidationError(["task.yaml 顶层必须是映射"])
        if raw.get("id") != root.name:
            raise TaskValidationError(["任务 ID 必须与任务目录一致；请使用复制任务创建新 ID"])
        fd, temp_name = tempfile.mkstemp(prefix=".task-preview-", suffix=".yaml", dir=root)
        os.close(fd)
        temp = Path(temp_name)
        try:
            temp.write_text(yaml_text, encoding="utf-8")
            TaskDefinitionLoader().load_file(temp)
        finally:
            temp.unlink(missing_ok=True)

    def preview(self, task_id: str, source_revision: str, yaml_text: str) -> TaskPreview:
        current = self.load(task_id)
        if current.revision != source_revision:
            raise ConflictError("task.yaml 已被外部修改，请重新加载")
        yaml_text=preserve_comments(current.yaml_text,yaml_text)
        self._validate(self._root(task_id), yaml_text)
        diff = "".join(difflib.unified_diff(current.yaml_text.splitlines(True), yaml_text.splitlines(True),
                                             fromfile="task.yaml（当前）", tofile="task.yaml（新）"))
        return TaskPreview(task_id, source_revision, yaml_text, diff)

    def commit(self, task_id: str, source_revision: str, yaml_text: str, layout: dict[str, Any]) -> TaskDocument:
        with self._write_lock:
            return self._commit(task_id, source_revision, yaml_text, layout)

    def _commit(self, task_id: str, source_revision: str, yaml_text: str, layout: dict[str, Any]) -> TaskDocument:
        if not isinstance(layout,dict) or set(layout)-{"nodes","viewport","workflow_order","schema_version","task_id","source_revision"}:raise ValueError("布局只允许位置、视口和标签顺序等展示字段")
        if not isinstance(layout.get("nodes",{}),dict):raise ValueError("layout.nodes 必须为映射")
        for node in layout.get("nodes",{}).values():
            if not isinstance(node,dict) or set(node)-{"x","y","position","width","height","color","collapsed","note"}:raise ValueError("节点布局含非法业务字段")
        preview = self.preview(task_id, source_revision, yaml_text)
        root = self._root(task_id)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = root / ".history" / stamp
        backup.mkdir(parents=True)
        task_path, layout_path = root / "task.yaml", root / "task.workflow.json"
        shutil.copy2(task_path, backup / "task.yaml")
        if layout_path.exists():
            shutil.copy2(layout_path, backup / "task.workflow.json")
        layout = dict(layout)
        layout.update({"schema_version": 1, "task_id": task_id, "source_revision": revision(preview.yaml_text)})
        task_temp, layout_temp = root / ".task.yaml.tmp", root / ".task.workflow.json.tmp"
        replaced=False
        try:
            task_temp.write_text(preview.yaml_text, encoding="utf-8")
            layout_temp.write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
            TaskDefinitionLoader().load_file(task_temp)
            if revision(task_path.read_text(encoding="utf-8")) != source_revision:
                raise ConflictError("写入前检测到外部修改，请重新加载")
            os.replace(task_temp, task_path)
            replaced=True
            os.replace(layout_temp, layout_path)
            return self.load(task_id)
        except Exception:
            if replaced:
                shutil.copy2(backup / "task.yaml", task_path)
                if (backup / "task.workflow.json").exists():
                    shutil.copy2(backup / "task.workflow.json", layout_path)
                else:
                    layout_path.unlink(missing_ok=True)
            task_temp.unlink(missing_ok=True)
            layout_temp.unlink(missing_ok=True)
            raise

