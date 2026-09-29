from __future__ import annotations

import io
import os
import re
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path, PurePosixPath
from typing import Any

import cv2
import numpy as np
from ruamel.yaml import YAML
from .scenes.loader import scene_manifest_paths

Rect = tuple[int, int, int, int]


class SearchRegionMode(StrEnum):
    FULL_SCREEN = "full-screen"
    PADDING = "padding"
    MANUAL = "manual"


@dataclass(frozen=True)
class TaskTemplateCapture:
    template_id: str
    relative_directory: str
    template_rect: Rect
    search_mode: SearchRegionMode = SearchRegionMode.PADDING
    padding: int = 80
    search_rect: Rect | None = None
    threshold: float = .97
    offset_x: int = 0
    offset_y: int = 0
    task_name: str = ""


@dataclass(frozen=True)
class SceneAnchorCapture:
    scene_id: str
    scene_name: str
    parent: str | None
    anchor_id: str
    template_rect: Rect
    search_mode: SearchRegionMode = SearchRegionMode.PADDING
    padding: int = 80
    search_rect: Rect | None = None
    threshold: float = .97
    return_workflow: str | None = None


@dataclass(frozen=True)
class OcrRegionCapture:
    recipe_id: str
    region: Rect
    minimum_confidence: float
    preprocess: dict[str, Any]
    pattern: str = ""
    defaults: dict[str, str] = field(default_factory=dict)
    sample_text: str = ""
    sample_confidence: float = 0.0
    sample_matched: bool = False
    sample_groups: dict[str, str | None] = field(default_factory=dict)
    task_name: str = ""
    search_region: Rect | None = None


@dataclass(frozen=True)
class ManifestDiff:
    kind: str
    manifest_path: Path
    old_text: str
    new_text: str
    image_path: Path
    image_bytes: bytes
    full_path: Path
    full_bytes: bytes
    history_root: Path

    @property
    def is_overwrite(self) -> bool:
        return self.manifest_path.exists() or self.image_path.exists()

    def summary(self) -> str:
        before = self.old_text.strip() or "<新文件>"
        return (
            f"类型: {self.kind}\n图片: {self.image_path}\n清单: {self.manifest_path}\n"
            f"完整截图: {self.full_path}\n\n--- 原 YAML ---\n{before}\n\n--- 新 YAML ---\n{self.new_text.strip()}"
        )


@dataclass(frozen=True)
class WriteResult:
    manifest_path: Path
    image_path: Path
    full_path: Path
    backup_directory: Path | None = None


@dataclass(frozen=True)
class OcrWriteResult:
    task_manifest_path: Path
    recipe_manifest_path: Path
    full_path: Path | None = None
    backup_directory: Path | None = None


def validate_id(value: str, label: str = "ID") -> None:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", value):
        raise ValueError(f"{label} 必须使用小写字母、数字和连字符，并以字母或数字开头")


def validate_scene_id(value: str) -> None:
    if not re.fullmatch(r"scene(?:\.[a-z0-9][a-z0-9-]*)+", value):
        raise ValueError("场景 ID 必须采用 scene.xxx 或 scene.xxx.yyy 格式")


def safe_relative_directory(value: str) -> Path:
    raw = value.strip().replace("\\", "/")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError("相对目录不得为绝对路径")
    normalized = raw.strip("/")
    path = PurePosixPath(normalized)
    if not normalized or path.is_absolute() or ".." in path.parts or "." in path.parts:
        raise ValueError("相对目录不能为空、不得为绝对路径，也不得包含 . 或 ..")
    if any(not re.fullmatch(r"[A-Za-z0-9_-]+", part) for part in path.parts):
        raise ValueError("相对目录每一段只能包含字母、数字、下划线和连字符")
    return Path(*path.parts)


def scene_id_to_relative_directory(scene_id: str) -> Path:
    validate_scene_id(scene_id)
    return Path(*scene_id.split(".")[1:])


def validate_rect(rect: Rect, width: int, height: int, label: str = "区域") -> None:
    x1, y1, x2, y2 = rect
    if not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height):
        raise ValueError(f"{label} {rect} 必须位于 {width}x{height} 画面内")


def expanded_pixel_region(rect: Rect, padding: int, width: int, height: int) -> Rect:
    if padding < 0:
        raise ValueError("外扩像素不得为负数")
    x1, y1, x2, y2 = rect
    return max(0, x1-padding), max(0, y1-padding), min(width, x2+padding), min(height, y2+padding)


def region_for(mode: SearchRegionMode, template_rect: Rect, padding: int, manual: Rect | None,
               width: int, height: int) -> dict[str, int] | None:
    validate_rect(template_rect, width, height, "模板区域")
    if mode == SearchRegionMode.FULL_SCREEN:
        return None
    rect = expanded_pixel_region(template_rect, padding, width, height) if mode == SearchRegionMode.PADDING else manual
    if rect is None:
        raise ValueError("手动搜索区域模式必须二次框选搜索区域")
    validate_rect(rect, width, height, "搜索区域")
    x1, y1, x2, y2 = rect
    tx1, ty1, tx2, ty2 = template_rect
    if not (x1 <= tx1 < tx2 <= x2 and y1 <= ty1 < ty2 <= y2):
        raise ValueError("搜索区域必须完整包含模板区域")
    return {"x": x1, "y": y1, "width": x2-x1, "height": y2-y1}


def _encode_png(image: np.ndarray) -> bytes:
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise OSError("PNG 编码失败")
    return encoded.tobytes()


class ManifestEditor:
    def __init__(self, tasks_root: Path, scenes_root: Path, captures_root: Path):
        self.tasks_root = tasks_root.resolve()
        self.scenes_root = scenes_root.resolve()
        self.captures_root = captures_root.resolve()
        self.yaml = YAML()
        self.yaml.preserve_quotes = True
        self.yaml.default_flow_style = False

    def _load(self, path: Path, default: dict[str, Any]):
        if not path.exists():
            return default, ""
        text = path.read_text(encoding="utf-8")
        return self.yaml.load(text) or default, text

    def _dump(self, data: Any) -> str:
        stream = io.StringIO()
        self.yaml.dump(data, stream)
        return stream.getvalue()

    @staticmethod
    def _timestamp() -> str:
        return datetime.now().strftime("%Y%m%d-%H%M%S-%f")

    def preview_task_template(self, screen: np.ndarray, task_id: str, capture: TaskTemplateCapture) -> ManifestDiff:
        validate_id(task_id, "任务 ID")
        validate_id(capture.template_id, "模板 ID")
        height, width = screen.shape[:2]
        validate_rect(capture.template_rect, width, height, "模板区域")
        if not 0 < capture.threshold <= 1:
            raise ValueError("匹配阈值必须在 (0, 1] 范围内")
        relative_dir = safe_relative_directory(capture.relative_directory)
        task_root = (self.tasks_root / task_id).resolve()
        image_path = (task_root / relative_dir / f"{capture.template_id}.png").resolve()
        image_path.relative_to(task_root)
        manifest = task_root / "task.yaml"
        skeleton = {
            "schema_version": 2, "id": task_id, "name": capture.task_name.strip() or task_id,
            "screen": {"width": width, "height": height}, "variables": {}, "templates": {},
            "workflows": {"main": {"steps": []}},
        }
        data, old = self._load(manifest, skeleton)
        data.setdefault("templates", {})
        entry: dict[str, Any] = {
            "file": image_path.relative_to(task_root).as_posix(),
            "threshold": float(capture.threshold),
        }
        region = region_for(capture.search_mode, capture.template_rect, capture.padding, capture.search_rect, width, height)
        if region is not None:
            entry["region"] = region
        if capture.offset_x or capture.offset_y:
            entry["offset"] = {"x": capture.offset_x, "y": capture.offset_y}
        data["templates"][capture.template_id] = entry
        x1, y1, x2, y2 = capture.template_rect
        stamp = self._timestamp()
        return ManifestDiff(
            "task-template", manifest, old, self._dump(data), image_path,
            _encode_png(screen[y1:y2, x1:x2]),
            self.captures_root / f"{stamp}-{task_id}-{capture.template_id}-full.png",
            _encode_png(screen), task_root / ".history" / stamp,
        )

    def _scene_manifests(self) -> dict[str, Path]:
        result = {}
        if self.scenes_root.exists():
            for path in scene_manifest_paths(self.scenes_root):
                raw = self.yaml.load(path.read_text(encoding="utf-8")) or {}
                scene_id = str(raw.get("id", ""))
                if scene_id in result:
                    raise ValueError(f"场景 ID 重复: {scene_id}")
                result[scene_id] = path
        return result

    def preview_scene_anchor(self, screen: np.ndarray, capture: SceneAnchorCapture) -> ManifestDiff:
        validate_scene_id(capture.scene_id)
        validate_id(capture.anchor_id, "锚点 ID")
        height, width = screen.shape[:2]
        validate_rect(capture.template_rect, width, height, "锚点区域")
        if not 0 < capture.threshold <= 1:
            raise ValueError("匹配阈值必须在 (0, 1] 范围内")
        manifests = self._scene_manifests()
        if capture.parent:
            validate_scene_id(capture.parent)
            if capture.parent not in manifests:
                raise ValueError(f"父场景不存在: {capture.parent}")
        parents: dict[str, str | None] = {}
        for scene_id, path in manifests.items():
            raw = self.yaml.load(path.read_text(encoding="utf-8")) or {}
            parents[scene_id] = str(raw["parent"]) if raw.get("parent") else None
        parents[capture.scene_id] = capture.parent
        for scene_id in parents:
            seen: set[str] = set()
            current: str | None = scene_id
            for _ in range(16):
                if current is None:
                    break
                if current in seen:
                    raise ValueError(f"场景父关系成环: {scene_id}")
                seen.add(current)
                current = parents.get(current)
            else:
                raise ValueError(f"场景层级超过 16: {scene_id}")
        manifest = manifests.get(capture.scene_id)
        expected = (self.scenes_root / scene_id_to_relative_directory(capture.scene_id) / "scene.yaml").resolve()
        if manifest is not None and manifest.resolve() != expected:
            raise ValueError(f"场景 {capture.scene_id} 不在规范目录: {manifest}；应为 {expected}")
        manifest = expected
        scene_root = manifest.parent
        image_path = scene_root / "anchors" / f"{capture.anchor_id}.png"
        skeleton = {
            "schema_version": 2, "id": capture.scene_id,
            "name": capture.scene_name.strip() or capture.scene_id,
            "parent": capture.parent, "anchors": [], "anchor_mode": "all",
        }
        data, old = self._load(manifest, skeleton)
        if str(data.get("id")) != capture.scene_id:
            raise ValueError(f"目标目录已有其他场景: {data.get('id')}")
        data["name"] = capture.scene_name.strip() or data.get("name") or capture.scene_id
        data["parent"] = capture.parent
        if capture.return_workflow:
            data["return_workflow"] = capture.return_workflow
        entry: dict[str, Any] = {"file": f"anchors/{capture.anchor_id}.png", "threshold": float(capture.threshold)}
        region = region_for(capture.search_mode, capture.template_rect, capture.padding, capture.search_rect, width, height)
        if region is not None:
            entry["region"] = region
        anchors = list(data.get("anchors") or [])
        index = next((i for i, item in enumerate(anchors) if item.get("file") == entry["file"]), None)
        if index is None:
            anchors.append(entry)
        else:
            anchors[index] = entry
        data["anchors"] = anchors
        x1, y1, x2, y2 = capture.template_rect
        stamp = self._timestamp()
        return ManifestDiff(
            "scene-anchor", manifest, old, self._dump(data), image_path,
            _encode_png(screen[y1:y2, x1:x2]),
            self.captures_root / f"{stamp}-{capture.scene_id}-{capture.anchor_id}-full.png",
            _encode_png(screen), scene_root / ".history" / stamp,
        )

    def preview_scene_template(self, screen: np.ndarray, scene_id: str, capture: TaskTemplateCapture) -> ManifestDiff:
        validate_scene_id(scene_id)
        validate_id(capture.template_id, "场景模板 ID")
        manifests = self._scene_manifests()
        if scene_id not in manifests:
            raise ValueError(f"场景不存在，请先采集场景锚点: {scene_id}")
        scene_manifest = manifests[scene_id]
        scene_root = scene_manifest.parent.resolve()
        expected = (self.scenes_root / scene_id_to_relative_directory(scene_id)).resolve()
        if scene_root != expected:
            raise ValueError(f"场景 {scene_id} 不在规范目录: {scene_root}")
        height, width = screen.shape[:2]
        validate_rect(capture.template_rect, width, height, "场景模板区域")
        relative_dir = safe_relative_directory(capture.relative_directory)
        image_path = (scene_root / relative_dir / f"{capture.template_id}.png").resolve()
        image_path.relative_to(scene_root)
        manifest = scene_root / "workflows.yaml"
        scene_raw = self.yaml.load(scene_manifest.read_text(encoding="utf-8")) or {}
        route_name = str(scene_raw.get("return_workflow") or "")
        workflows: dict[str, Any] = {"main": {"steps": []}}
        if route_name and route_name != "main":
            workflows[route_name] = {"steps": []}
        skeleton = {
            "schema_version": 2,
            "id": scene_id.replace(".", "-") + "-routes",
            "name": f"{scene_raw.get('name', scene_id)}返回路线",
            "screen": {"width": width, "height": height},
            "variables": {}, "templates": {}, "workflows": workflows,
        }
        data, old = self._load(manifest, skeleton)
        data.setdefault("templates", {})
        entry: dict[str, Any] = {
            "file": image_path.relative_to(scene_root).as_posix(),
            "threshold": float(capture.threshold),
        }
        region = region_for(capture.search_mode, capture.template_rect, capture.padding, capture.search_rect, width, height)
        if region is not None:
            entry["region"] = region
        if capture.offset_x or capture.offset_y:
            entry["offset"] = {"x": capture.offset_x, "y": capture.offset_y}
        data["templates"][capture.template_id] = entry
        x1,y1,x2,y2 = capture.template_rect
        stamp = self._timestamp()
        return ManifestDiff(
            "scene-template", manifest, old, self._dump(data), image_path,
            _encode_png(screen[y1:y2,x1:x2]),
            self.captures_root / f"{stamp}-{scene_id}-{capture.template_id}-full.png",
            _encode_png(screen), scene_root / ".history" / stamp,
        )

    def commit(self, diff: ManifestDiff) -> WriteResult:
        self.yaml.load(diff.new_text)
        old_manifest = diff.manifest_path.read_bytes() if diff.manifest_path.exists() else None
        old_image = diff.image_path.read_bytes() if diff.image_path.exists() else None
        backup = None
        existing = [path for path in (diff.manifest_path, diff.image_path) if path.exists()]
        if existing:
            backup = diff.history_root
            backup.mkdir(parents=True, exist_ok=False)
            for path in existing:
                shutil.copy2(path, backup / path.name)
        diff.image_path.parent.mkdir(parents=True, exist_ok=True)
        diff.full_path.parent.mkdir(parents=True, exist_ok=True)
        diff.manifest_path.parent.mkdir(parents=True, exist_ok=True)
        image_tmp = diff.image_path.with_suffix(diff.image_path.suffix + ".tmp")
        manifest_tmp = diff.manifest_path.with_suffix(".yaml.tmp")
        try:
            image_tmp.write_bytes(diff.image_bytes)
            manifest_tmp.write_text(diff.new_text, encoding="utf-8")
            self.yaml.load(manifest_tmp.read_text(encoding="utf-8"))
            os.replace(image_tmp, diff.image_path)
            os.replace(manifest_tmp, diff.manifest_path)
            if diff.kind == "task-template":
                from .workflow import TaskDefinitionLoader
                TaskDefinitionLoader().load(diff.manifest_path.parent)
            elif diff.kind == "scene-template":
                from .workflow import TaskDefinitionLoader
                TaskDefinitionLoader().load_file(diff.manifest_path)
                from .scenes import SceneLoader
                SceneLoader().load(self.scenes_root, allow_drafts=True)
            elif diff.kind == "scene-anchor":
                from .scenes import SceneLoader
                SceneLoader().load(self.scenes_root, allow_drafts=True)
            diff.full_path.write_bytes(diff.full_bytes)
        except Exception:
            if old_manifest is None:
                diff.manifest_path.unlink(missing_ok=True)
            else:
                diff.manifest_path.write_bytes(old_manifest)
            if old_image is None:
                diff.image_path.unlink(missing_ok=True)
            else:
                diff.image_path.write_bytes(old_image)
            raise
        finally:
            image_tmp.unlink(missing_ok=True)
            manifest_tmp.unlink(missing_ok=True)
        return WriteResult(diff.manifest_path, diff.image_path, diff.full_path, backup)


class CaptureWriter:
    def __init__(self, editor: ManifestEditor):
        self.editor = editor

    def write_task_template(self, diff: ManifestDiff) -> WriteResult:
        if diff.kind != "task-template":
            raise ValueError("差异不是任务模板")
        return self.editor.commit(diff)

    def write_scene_anchor(self, diff: ManifestDiff) -> WriteResult:
        if diff.kind != "scene-anchor":
            raise ValueError("差异不是场景锚点")
        return self.editor.commit(diff)

    def write_scene_template(self, diff: ManifestDiff) -> WriteResult:
        if diff.kind != "scene-template":
            raise ValueError("差异不是场景工作流模板")
        return self.editor.commit(diff)

    def _ocr_documents(self, task_id: str, capture: OcrRegionCapture, *, source=None):
        validate_id(task_id, "任务 ID")
        validate_id(capture.recipe_id, "OCR 配方 ID")
        task_root = (self.editor.tasks_root / task_id).resolve()
        manifest = task_root / "task.yaml"
        skeleton = {
            "schema_version": 2, "id": task_id, "name": capture.task_name.strip() or task_id,
            "screen": {"width": 720, "height": 1280}, "variables": {}, "templates": {},
            "workflows": {"main": {"steps": []}},
        }
        task, old_text = self.editor._load(manifest, skeleton)
        if source is not None:
            import copy
            task=copy.deepcopy(source)
        variables = task.setdefault("variables", {})
        workflows = task.setdefault("workflows", {})
        if not isinstance(variables, dict):
            raise ValueError("task.yaml 的 variables 必须是映射，不能使用列表")
        if not isinstance(workflows, dict):
            raise ValueError("task.yaml 的 workflows 必须是映射")
        main = workflows.setdefault("main", {"steps": []})
        steps = main.setdefault("steps", [])
        if not isinstance(steps, list):
            raise ValueError("task.yaml 的 workflows.main.steps 必须是列表")

        prefix = capture.recipe_id.replace("-", "_")
        generated_variables = {
            f"{prefix}_raw": {"type": "string", "default": ""},
            f"{prefix}_confidence": {"type": "float", "default": 0.0},
            f"{prefix}_accepted": {"type": "boolean", "default": False},
            f"{prefix}_matched": {"type": "boolean", "default": False},
        }
        generated_variables.update({
            f"{prefix}_{name}_text": {"type": "string", "default": str(default)}
            for name, default in capture.defaults.items()
        })
        variables.update(generated_variables)
        x1, y1, x2, y2 = capture.region
        groups = {
            name: {"output": f"{prefix}_{name}_text", "default": str(default)}
            for name, default in capture.defaults.items()
        }
        generated_steps = [
            {
                "id": f"read-{capture.recipe_id}", "type": "ocr",
                "region": {"x": x1, "y": y1, "width": x2-x1, "height": y2-y1},
                "output": f"{prefix}_raw", "confidence_output": f"{prefix}_confidence",
                "accepted_output": f"{prefix}_accepted",
                "minimum_confidence": capture.minimum_confidence,
                "preprocess": capture.preprocess,
            },
            {
                "id": f"extract-{capture.recipe_id}", "type": "regex",
                "input": f"{prefix}_raw", "pattern": capture.pattern,
                "matched_output": f"{prefix}_matched", "groups": groups,
            },
        ]
        generated_ids = {item["id"] for item in generated_steps}
        positions = [index for index, item in enumerate(steps) if isinstance(item, dict) and item.get("id") in generated_ids]
        insertion = min(positions) if positions else len(steps)
        steps[:] = [item for item in steps if not (isinstance(item, dict) and item.get("id") in generated_ids)]
        for offset, item in enumerate(generated_steps):
            steps.insert(insertion + offset, item)

        recipe = {
            "schema_version": 2,
            "id": capture.recipe_id,
            "name": f"{capture.recipe_id} OCR 配方",
            "screen": {"width": 720, "height": 1280},
            "variables": generated_variables,
            "templates": {},
            "workflows": {"main": {"steps": generated_steps}},
            "capture_sample": {
                "text": capture.sample_text, "confidence": capture.sample_confidence,
                "matched": capture.sample_matched, "groups": capture.sample_groups,
            },
        }
        if capture.search_region is not None:
            sx1, sy1, sx2, sy2 = capture.search_region
            recipe["search_region"] = {"x": sx1, "y": sy1, "width": sx2-sx1, "height": sy2-sy1}
        return task_root, manifest, old_text, task, recipe

    def preview_ocr_recipe(self, task_id: str, capture: OcrRegionCapture) -> str:
        return self.editor._dump(self._ocr_documents(task_id, capture)[3])

    def write_ocr_recipe(self, task_id: str, capture: OcrRegionCapture, screen: np.ndarray | None = None, *, recipe_only: bool = False) -> OcrWriteResult:
        task_root, manifest, _old_text, task, recipe = self._ocr_documents(task_id, capture)
        path = task_root / "ocr" / f"{capture.recipe_id}.yaml"
        stamp = self.editor._timestamp()
        backup = None
        existing = [item for item in (manifest, path) if item.exists()]
        if existing:
            backup = task_root / ".history" / stamp
            backup.mkdir(parents=True, exist_ok=False)
            if manifest.exists():
                shutil.copy2(manifest, backup / "task.yaml")
            if path.exists():
                shutil.copy2(path, backup / f"ocr-{path.name}")
        old_manifest = manifest.read_bytes() if manifest.exists() else None
        old_recipe = path.read_bytes() if path.exists() else None
        task_root.mkdir(parents=True, exist_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        manifest_tmp = manifest.with_suffix(".yaml.tmp")
        recipe_tmp = path.with_suffix(".yaml.tmp")
        try:
            manifest_tmp.write_text(self.editor._dump(task), encoding="utf-8")
            recipe_tmp.write_text(self.editor._dump(recipe), encoding="utf-8")
            if not recipe_only:os.replace(manifest_tmp, manifest)
            os.replace(recipe_tmp, path)
            from .workflow import TaskDefinitionLoader
            TaskDefinitionLoader().load(task_root)
            TaskDefinitionLoader().load_file(path)
        except Exception:
            if old_manifest is None: manifest.unlink(missing_ok=True)
            else: manifest.write_bytes(old_manifest)
            if old_recipe is None: path.unlink(missing_ok=True)
            else: path.write_bytes(old_recipe)
            raise
        finally:
            manifest_tmp.unlink(missing_ok=True)
            recipe_tmp.unlink(missing_ok=True)
        full = None
        if screen is not None:
            self.editor.captures_root.mkdir(parents=True, exist_ok=True)
            full = self.editor.captures_root / f"{stamp}-{task_id}-{capture.recipe_id}-full.png"
            full.write_bytes(_encode_png(screen))
        return OcrWriteResult(manifest, path, full, backup)
