"""Recoverable deletion for workbench Task, Scene and Popup documents."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
from datetime import datetime, timezone
from pathlib import Path

from ..collector import scene_id_to_relative_directory
from ..yaml_validation import strict_load
from .documents import ConflictError


KINDS = {"task", "scene", "popup"}


class DocumentTrashService:
    def __init__(self, tasks, scenes, popups, config, busy=lambda *_: False):
        self.services = {"task": tasks, "scene": scenes, "popup": popups}
        self.config, self.busy, self.lock = config, busy, tasks._write_lock

    def _root(self, kind: str, document_id: str) -> Path:
        if kind not in KINDS:
            raise ValueError("未知文档类型")
        service = self.services[kind]
        if kind == "scene":
            root = (service.tasks_root / scene_id_to_relative_directory(document_id)).resolve()
        else:
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", document_id):
                raise ValueError("文档 ID 无效")
            root = (service.tasks_root / document_id).resolve()
        if not root.is_relative_to(service.tasks_root):
            raise ValueError("文档路径越界")
        return root

    def _trash_root(self, kind: str) -> Path:
        return self.services[kind].tasks_root.parent / ".trash" / "documents" / kind

    @staticmethod
    def _stats(root: Path) -> tuple[int, int]:
        files = [path for path in root.rglob("*") if path.is_file()]
        return len(files), sum(path.stat().st_size for path in files)

    @staticmethod
    def _fingerprint(root: Path) -> str:
        digest = hashlib.sha256()
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes())
        return digest.hexdigest()

    def _summary(self, kind: str, document_id: str) -> dict:
        root = self._root(kind, document_id)
        if not root.is_dir():
            raise FileNotFoundError(f"文档不存在：{kind}/{document_id}")
        name = document_id
        manifest = root / ({"task": "task.yaml", "scene": "scene.yaml", "popup": "interrupt.yaml"}[kind])
        try:
            raw = strict_load(manifest.read_text(encoding="utf-8")) or {}
            name = str(raw.get("name") or document_id)
        except Exception:
            pass
        count, size = self._stats(root)
        return {"kind": kind, "id": document_id, "name": name, "file_count": count,
                "bytes": size, "fingerprint": self._fingerprint(root)}

    def list(self) -> list[dict]:
        result = []
        for kind in sorted(KINDS):
            base = self._trash_root(kind)
            for metadata in sorted(base.glob("*/trash.json"), reverse=True) if base.exists() else []:
                try:
                    item = json.loads(metadata.read_text(encoding="utf-8"))
                    document = metadata.parent / "document"
                    if item.get("kind") != kind or not document.is_dir():
                        continue
                    count, size = self._stats(document)
                    result.append({**item, "file_count": count, "bytes": size, "fingerprint": self._fingerprint(document)})
                except (OSError, ValueError, TypeError):
                    continue
        return sorted(result, key=lambda item: item.get("deleted_at", ""), reverse=True)

    @staticmethod
    def _walk_nodes(raw):
        def visit(items, workflow):
            for node in items or []:
                if not isinstance(node, dict):
                    continue
                yield workflow, node
                for branch in ("then", "else", "body"):
                    yield from visit(node.get(branch), workflow)
        for workflow, value in (raw.get("workflows") or {}).items():
            yield from visit((value or {}).get("steps"), workflow)

    def _workflow_files(self):
        for kind, service in self.services.items():
            pattern = "*/task.yaml" if kind == "task" else "**/workflows.yaml" if kind == "scene" else "*/workflows.yaml"
            for path in service.tasks_root.glob(pattern) if service.tasks_root.exists() else []:
                if ".history" not in path.parts:
                    yield kind, path

    def _references(self, selected: set[tuple[str, str]]) -> list[dict]:
        blockers = []
        task_ids = {item[1] for item in selected if item[0] == "task"}
        scene_ids = {item[1] for item in selected if item[0] == "scene"}
        popup_ids = {item[1] for item in selected if item[0] == "popup"}
        for kind, path in self._workflow_files():
            owner = path.parent.name
            if kind == "scene":
                owner = "scene." + ".".join(path.parent.relative_to(self.services[kind].tasks_root).parts)
            if (kind, owner) in selected:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            try:
                raw = strict_load(text) or {}
            except Exception as exc:
                if any(target in text for target in task_ids | scene_ids | popup_ids):
                    blockers.append({"kind": "unreadable-reference", "source": f"{kind}/{owner}", "message": str(exc)})
                continue
            for workflow, node in self._walk_nodes(raw):
                target = node.get("task") if node.get("type") == "call-workflow" else None
                target_kind=node.get('document_kind','task')
                if target and (target_kind,target) in selected:
                    blockers.append({"kind": "call-workflow", "source": f"{kind}/{owner}", "location": f"{workflow}/{node.get('id')}", "target": target})
                def contains_scene(value, target):
                    if isinstance(value, dict):return any(contains_scene(item,target) for item in value.values())
                    if isinstance(value, list):return any(contains_scene(item,target) for item in value)
                    return isinstance(value,str) and bool(re.search(r"\bcontains\s*\(\s*['\"]"+re.escape(target)+r"['\"]\s*\)",value))
                for target in scene_ids:
                    if contains_scene({key:value for key,value in node.items() if key not in {"id","type","then","else","body"}},target):
                        blockers.append({"kind": "scene-expression", "source": f"{kind}/{owner}", "location": f"{workflow}/{node.get('id')}", "target": target})
        for item in self.services["scene"].list_scenes():
            if ("scene", item.get("id")) not in selected and item.get("parent") in scene_ids:
                blockers.append({"kind": "scene-parent", "source": f"scene/{item.get('id')}", "target": item.get("parent")})
        for manifest in self.services["scene"].tasks_root.rglob("scene.yaml") if self.services["scene"].tasks_root.exists() else []:
            owner="scene."+".".join(manifest.parent.relative_to(self.services["scene"].tasks_root).parts)
            if ("scene",owner) in selected:continue
            text=manifest.read_text(encoding="utf-8",errors="replace")
            try:strict_load(text)
            except Exception as exc:
                if any(target in text for target in scene_ids):blockers.append({"kind":"unreadable-reference","source":f"scene/{owner}","message":str(exc)})
        automation = self.config.automation_path
        if automation.is_file() and (task_ids or popup_ids):
            text = automation.read_text(encoding="utf-8", errors="replace")
            try:
                raw = strict_load(text) or {}
                for profile_id, profile in (raw.get("profiles") or {}).items():
                    profile = profile or {}
                    for popup_id in popup_ids:
                        if popup_id in (profile.get("enabled_interrupts") or []) or popup_id in (profile.get("interrupt_inputs") or {}):
                            blockers.append({"kind": "automation-popup", "source": f"profile/{profile_id}", "target": popup_id})
                    for section in ("routine", "scheduled", "random"):
                        for entry in profile.get(section) or []:
                            task_id = entry.get("task")
                            if task_id in task_ids:
                                blockers.append({"kind": "automation-task", "source": f"profile/{profile_id}/{section}", "target": task_id})
                            for popup_id in popup_ids:
                                if popup_id in (entry.get("interrupts") or []) or popup_id in (entry.get("interrupt_inputs") or {}):
                                    blockers.append({"kind": "automation-popup", "source": f"profile/{profile_id}/{section}/{task_id or entry.get('id')}", "target": popup_id})
                    for index,group in enumerate(profile.get("round_sequence") or []):
                        for task_id in task_ids.intersection(group.get("tasks") or []):
                            blockers.append({"kind":"automation-task","source":f"profile/{profile_id}/round_sequence/{index}","target":task_id})
            except Exception as exc:
                if any(target in text for target in task_ids | popup_ids):
                    blockers.append({"kind": "unreadable-reference", "source": str(automation), "message": str(exc)})
        return blockers

    def preview(self, request: dict) -> dict:
        operation = request.get("operation")
        if operation not in {"delete", "restore", "purge"}:
            raise ValueError("文档操作必须为 delete、restore 或 purge")
        if operation == "delete":
            raw_items = request.get("documents")
            if not isinstance(raw_items, list) or not raw_items:
                raise ValueError("请选择要删除的文档")
            selected = {(str(item.get("kind")), str(item.get("id"))) for item in raw_items if isinstance(item, dict)}
            if len(selected) != len(raw_items) or any(kind not in KINDS for kind, _ in selected):
                raise ValueError("删除文档列表无效或重复")
            items = [self._summary(*key) for key in sorted(selected)]
            blockers = self._references(selected)
            if ("scene", "scene.home") in selected:
                blockers.append({"kind": "protected", "source": "scene/scene.home", "message": "主页 Scene 永远不能删除"})
            for item in items:
                if self.busy(item["kind"], item["id"]):
                    blockers.append({"kind": "active-run", "source": f"{item['kind']}/{item['id']}", "message": "活动运行正在使用该文档"})
            return {"operation": operation, "items": items, "blockers": blockers, "can_commit": not blockers}
        trash = {item["trash_id"]: item for item in self.list()}
        ids = request.get("trash_ids")
        if not isinstance(ids, list) or not ids or len(set(ids)) != len(ids):
            raise ValueError("请选择有效的回收站项目")
        if any(item not in trash for item in ids):
            raise FileNotFoundError("回收站项目不存在或已变化")
        items = [trash[item] for item in ids]
        blockers = []
        if operation == "restore":
            for item in items:
                if self._root(item["kind"], item["id"]).exists():
                    blockers.append({"kind": "id-conflict", "source": f"{item['kind']}/{item['id']}", "message": "同 ID 文档已经存在"})
                if item["kind"] == "scene" and item["id"] != "scene.home":
                    parent_id = ".".join(item["id"].split(".")[:-1])
                    selected_ids = {entry["id"] for entry in items if entry["kind"] == "scene"}
                    if parent_id not in selected_ids and not self._root("scene", parent_id).joinpath("scene.yaml").is_file():
                        blockers.append({"kind": "missing-parent", "source": f"scene/{item['id']}", "message": f"请先恢复父 Scene {parent_id}"})
        return {"operation": operation, "items": items, "blockers": blockers, "can_commit": not blockers}

    def commit(self, preview: dict) -> dict:
        if preview.get("blockers"):
            raise ConflictError("存在引用或安全阻止项，不能执行")
        operation, items = preview["operation"], preview["items"]
        moved = []
        with self.lock:
            if operation == "delete":
                for item in items:
                    if self._summary(item["kind"], item["id"])["fingerprint"] != item["fingerprint"]:
                        raise ConflictError("文档在预览后已变化，请重新预览")
                try:
                    order = sorted(items, key=lambda item: item["id"].count("."), reverse=True)
                    for item in order:
                        trash_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + secrets.token_hex(4)
                        entry = self._trash_root(item["kind"]) / trash_id
                        entry.mkdir(parents=True)
                        source, target = self._root(item["kind"], item["id"]), entry / "document"
                        os.replace(source, target)
                        moved.append((target, source, entry))
                        metadata = {**item, "trash_id": trash_id, "deleted_at": datetime.now(timezone.utc).isoformat()}
                        (entry / "trash.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
                except Exception:
                    for target, source, entry in reversed(moved):
                        if target.exists() and not source.exists():
                            source.parent.mkdir(parents=True, exist_ok=True); os.replace(target, source)
                        shutil.rmtree(entry, ignore_errors=True)
                    raise
            elif operation == "restore":
                order = sorted(items, key=lambda item: item["id"].count("."))
                try:
                    for item in order:
                        entry = self._trash_root(item["kind"]) / item["trash_id"]
                        source, target = entry / "document", self._root(item["kind"], item["id"])
                        if target.exists():
                            raise ConflictError(f"同 ID 文档已经存在：{item['id']}")
                        target.parent.mkdir(parents=True, exist_ok=True); os.replace(source, target)
                        moved.append((target, source, entry))
                    for _, _, entry in moved:
                        shutil.rmtree(entry, ignore_errors=True)
                except Exception:
                    for target, source, _ in reversed(moved):
                        if target.exists() and not source.exists():
                            source.parent.mkdir(parents=True, exist_ok=True); os.replace(target, source)
                    raise
            else:
                for item in items:
                    shutil.rmtree(self._trash_root(item["kind"]) / item["trash_id"])
        return {"operation": operation, "count": len(items), "trash": self.list()}
