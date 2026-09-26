from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import io
import time
from threading import RLock
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from ..yaml_validation import strict_load
from ruamel.yaml import YAML

from ..workflow import TaskDefinitionLoader, TaskValidationError
from ..workflow.library import WorkflowLibrary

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
    kind: str = 'task'
    diagnostics: tuple[str, ...] = ()
    scope_review: dict | None = None


@dataclass(frozen=True)
class TaskPreview:
    task_id: str
    revision: str
    yaml_text: str
    diff: str


def revision(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _file_sig(path: Path):
    """文件签名 (mtime_ns,size)；不存在返回 None。"""
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


def _library_signature(config) -> str:
    """聚合任务/场景/弹窗全部文档签名，任一文档变化即变化。纯 stat，不读内容。"""
    if config is None:
        return "no-config"
    roots_patterns = (
        (getattr(config, "tasks_path", None), ("*/task.yaml",)),
        (getattr(config, "scenes_path", None), ("**/scene.yaml", "**/workflows.yaml")),
        (getattr(config, "interrupts_path", None), ("*/interrupt.yaml", "*/workflows.yaml")),
    )
    entries: list[str] = []
    for root, patterns in roots_patterns:
        if not root:
            continue
        resolved_root = root.resolve()
        for pattern in patterns:
            for candidate in resolved_root.glob(pattern):
                try:
                    rel = candidate.resolve().relative_to(resolved_root).as_posix()
                except ValueError:
                    rel = "<outside>"
                entries.append(f"{resolved_root.name}/{rel}:{_file_sig(candidate)}")
    entries.sort()
    return hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()


def preserve_comments(current: str, proposed: str) -> str:
    """按节点 ID 合并，保留原 YAML 注释；任务业务内容仍完全来自新草稿。"""
    strict_load(current)
    incoming=strict_load(proposed)
    parser=YAML();original=parser.load(current)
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


TEMPLATE_ASSET_DIRS = ("states", "actions")


def _template_asset_files(root: Path) -> set[str]:
    """可作为模板匹配的 PNG：任务目录 states/ 与 actions/ 顶层。

    anchors/ 下是场景/弹窗锚点，其注册位置（scene.yaml/interrupt.yaml 的 anchors）
    与 raw.templates 不同，故不纳入此处对账，避免把锚点误登记成工作流模板。
    """
    files: set[str] = set()
    for dirname in TEMPLATE_ASSET_DIRS:
        directory = root / dirname
        if not directory.is_dir():
            continue
        for path in directory.glob("*.png"):
            if path.is_file():
                files.add(path.relative_to(root).as_posix())
    return files


def _asset_template_entry(root: Path, file: str) -> dict[str, Any]:
    """为已采集、尚未登记的 PNG 生成模板注册项；优先沿用采集时写入元数据的识别参数。"""
    meta: dict[str, Any] = {}
    meta_path = root / "assets.metadata.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8")).get(file, {}) or {}
        except (OSError, json.JSONDecodeError):
            meta = {}
    entry: dict[str, Any] = {"file": file, "threshold": float(meta.get("threshold", 0.86))}
    region = meta.get("region")
    if isinstance(region, dict) and set(region) == {"x", "y", "width", "height"}:
        entry["region"] = region
    offset = meta.get("offset")
    if isinstance(offset, dict) and set(offset) == {"x", "y"}:
        entry["offset"] = offset
    return entry


def reconcile_templates_raw(root: Path, raw: dict[str, Any]) -> bool:
    """以磁盘 states/actions 下 PNG 为权威，双向对账 raw.templates：

    - PNG 存在但没有任何模板登记指向它 -> 自动登记（id 默认取文件名 stem，冲突则加后缀）；
    - 模板登记的 file 已不在磁盘 -> 删除登记（删图即删注册）；
    - 已登记且文件仍在 -> 原样保留用户自定义的 id/threshold/region/offset。
    返回 raw 是否被修改。
    """
    existing = raw.get("templates")
    templates = dict(existing) if isinstance(existing, dict) else {}
    covered_files: set[str] = set()
    for spec in templates.values():
        if isinstance(spec, dict) and isinstance(spec.get("file"), str):
            covered_files.add(spec["file"])

    changed = False
    # 反注册：登记项指向的文件已从磁盘消失。直接以“文件是否存在”判断，不受目录枚举口径影响。
    root_resolved = root.resolve()
    for name, spec in list(templates.items()):
        file_ref = spec.get("file") if isinstance(spec, dict) else None
        if not isinstance(file_ref, str):
            continue
        candidate = root / file_ref
        try:
            still_exists = candidate.resolve().is_relative_to(root_resolved) and candidate.is_file()
        except (OSError, ValueError):
            still_exists = False
        if not still_exists:
            del templates[name]
            covered_files.discard(file_ref)
            changed = True

    # 补注册：states/actions 顶层有 PNG、但没有任何登记指向它。
    on_disk = _template_asset_files(root)
    used_ids = set(templates)
    for file in sorted(on_disk - covered_files):
        stem = Path(file).stem
        new_id = stem
        suffix = 2
        while new_id in used_ids:
            new_id = f"{stem}-{suffix}"
            suffix += 1
        templates[new_id] = _asset_template_entry(root, file)
        used_ids.add(new_id)
        changed = True

    if changed:
        raw["templates"] = templates
    return changed


def reconcile_template_assets(root: Path, yaml_text: str) -> str:
    """保存前对 YAML 文本做模板-素材对账并保留注释；若引用的图确实缺失，随后由校验报“未知模板”。"""
    raw = strict_load(yaml_text)
    if not isinstance(raw, dict) or not reconcile_templates_raw(root, raw):
        return yaml_text
    return preserve_comments(yaml_text, yaml.safe_dump(raw, allow_unicode=True, sort_keys=False))


class _SignatureCache:
    """共享的全库签名缓存：TTL 兜底外部改动，写后可主动失效。"""
    def __init__(self, config, ttl_seconds: float = 1.0):
        self._config = config
        self._ttl = ttl_seconds
        self._value: str | None = None
        self._expires = 0.0
        self._lock = RLock()

    def get(self) -> str:
        now = time.monotonic()
        with self._lock:
            if self._value is None or now >= self._expires:
                self._value = _library_signature(self._config)
                self._expires = now + self._ttl
            return self._value

    def invalidate(self) -> None:
        with self._lock:
            self._value = None
            self._expires = 0.0


class TaskDocumentService:
    kind = "task"
    filename = "task.yaml"
    layout_filename = "task.workflow.json"
    def __init__(self, tasks_root: Path, config=None):
        self.config=config
        self.tasks_root = tasks_root.resolve()
        self._write_lock = RLock()
        # 只读记忆化缓存：键固定、按文件签名(mtime_ns,size)惰性失效，内容变化即自动重算并覆盖
        self._def_cache: dict[str, tuple[Any, Any]] = {}
        self._doc_cache: dict[str, tuple[Any, Any]] = {}
        self._list_cache: dict[str, tuple[Any, Any]] = {}
        self._sig_cache = _SignatureCache(config)

    def _library_sig(self) -> str:
        return self._sig_cache.get()

    def invalidate_catalog_cache(self) -> None:
        self._sig_cache.invalidate()

    def _cached_definition(self, path: Path):
        path = path.resolve()
        key = str(path)
        sig = _file_sig(path)
        with self._write_lock:
            hit = self._def_cache.get(key)
            if hit is not None and hit[0] == sig:
                return hit[1]
        definition = TaskDefinitionLoader().load_file(path)
        with self._write_lock:
            self._def_cache[key] = (sig, definition)
        return definition

    def _workflow_library(self,overrides=None):
        return WorkflowLibrary(getattr(self,"library_root",self.tasks_root),overrides,scenes_root=getattr(self.config,'scenes_path',None),popups_root=getattr(self.config,'interrupts_path',None))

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
        sig = self._library_sig()
        with self._write_lock:
            hit = self._list_cache.get("tasks")
            if hit is not None and hit[0] == sig:
                return hit[1]
        result = self._list_tasks_uncached()
        with self._write_lock:
            self._list_cache["tasks"] = (sig, result)
        return result

    def _list_tasks_uncached(self) -> list[dict[str, Any]]:
        output = []
        if not self.tasks_root.exists():
            return output
        for path in sorted(self.tasks_root.glob("*/task.yaml")):
            try:
                raw = strict_load(path.read_text(encoding="utf-8")) or {}
                output.append({"id": path.parent.name, "name": str(raw.get("name") or path.parent.name)})
            except (OSError, yaml.YAMLError, AttributeError) as exc:
                output.append({"id": path.parent.name, "name": path.parent.name, "invalid": True, "error": str(exc)})
        return output

    def load(self, task_id: str) -> TaskDocument:
        try:
            root = self._root(task_id)
            path = root / self.filename
            layout_path = root / self.layout_filename
            key_sig = (_file_sig(path), _file_sig(layout_path), self._library_sig())
        except (ValueError, OSError):
            # 让 _load_uncached 抛出与原来一致的异常
            return self._load_uncached(task_id)
        with self._write_lock:
            hit = self._doc_cache.get(task_id)
            if hit is not None and hit[0] == key_sig:
                return hit[1]
        document = self._load_uncached(task_id)
        with self._write_lock:
            self._doc_cache[task_id] = (key_sig, document)
        return document

    def _load_uncached(self, task_id: str) -> TaskDocument:
        root = self._root(task_id)
        path = root / self.filename
        if not path.resolve().is_relative_to(root):raise ValueError('流程文档路径越界')
        text = path.read_text(encoding="utf-8")
        raw = strict_load(text) or {}
        if not isinstance(raw,dict) or not isinstance(raw.get('workflows'),dict):
            raise TaskValidationError(['文档必须包含 workflows 映射'])
        # 读取即对账：已采集的 states/actions PNG 直接出现在 raw.templates（内存视图，磁盘在下次保存时固化）。
        reconcile_templates_raw(root, raw)
        diagnostics=()
        try:
            definition=self._cached_definition(path)
            self._workflow_library({definition.id:definition,(self.kind,task_id):definition}).validate(definition)
        except (ValueError,OSError) as exc:diagnostics=tuple(getattr(exc,"errors",[str(exc)]))
        layout_path = root / self.layout_filename
        if not layout_path.resolve().is_relative_to(root):raise ValueError('布局文档路径越界')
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
        from ..workflow.scope_review import scope_review
        return TaskDocument(task_id, revision(text), text, raw, layout, self.kind,diagnostics,scope_review(raw))

    def create(self, task_id: str, name: str) -> TaskDocument:
        root = self._root(task_id)
        if root.exists():
            raise ConflictError(f"任务已存在: {task_id}")
        root.mkdir(parents=True)
        text = yaml.safe_dump({"schema_version": 2, "id": task_id, "name": name.strip() or task_id,
            "screen": {"width": 720, "height": 1280}, "variables": {}, "templates": {},
            "workflows": {"main": {"steps": []}}}, allow_unicode=True, sort_keys=False)
        (root / self.filename).write_text(text, encoding="utf-8")
        self._sig_cache.invalidate()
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
        raw = strict_load(path.read_text(encoding="utf-8")) or {}
        raw["id"], raw["name"] = target_id, name.strip() or target_id
        path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
        layout = target / "task.workflow.json"
        if layout.exists():
            layout.unlink()
        self._sig_cache.invalidate()
        return self.load(target_id)

    def _validate(self, root: Path, yaml_text: str) -> None:
        raw = strict_load(yaml_text)
        if not isinstance(raw, dict):
            raise TaskValidationError(["task.yaml 顶层必须是映射"])
        if raw.get("id") != root.name:
            raise TaskValidationError(["任务 ID 必须与任务目录一致；请使用复制任务创建新 ID"])
        proposed = TaskDefinitionLoader().load_raw(raw, root)
        library = self._workflow_library({proposed.id: proposed,('task',proposed.id):proposed})
        library.validate(proposed)
        def references(value):
            # Inspect syntax nodes without collapsing duplicate keys in unrelated documents.
            if isinstance(value, yaml.MappingNode):
                pairs=[(k.value,v.value) for k,v in value.value if isinstance(k,yaml.ScalarNode) and isinstance(v,yaml.ScalarNode)]
                return (('type','call-workflow') in pairs and ('task',proposed.id) in pairs) or any(references(v) for _,v in value.value)
            return isinstance(value,yaml.SequenceNode) and any(references(v) for v in value.value)
        # Check direct consumers; validation traverses their transitive dependencies.
        for path in self.tasks_root.glob("*/task.yaml"):
            if path.parent.resolve() == root.resolve():
                continue
            source = yaml.compose(path.read_text(encoding="utf-8"))
            if references(source):
                caller = library.resolve(path.parent.name)
                try:
                    library.validate(caller)
                except TaskValidationError as exc:
                    raise TaskValidationError([f"被任务 {caller.id} 引用，拒绝破坏性保存: {exc}"]) from exc
        if self.config is not None:
            from ..workflow.parameters import bind_inputs, main_arguments
            from ..orchestration.config import validate_complete_when
            for path in self.config.scenes_path.rglob('workflows.yaml'):
                if not path.resolve().is_relative_to(self.config.scenes_path.resolve()):raise ValueError('Scene 文档路径越界')
                source=yaml.compose(path.read_text(encoding='utf-8'))
                if references(source):
                    try:library.validate(TaskDefinitionLoader().load_file(path))
                    except ValueError as exc:raise TaskValidationError([f'被 Scene {path.parent.name} 引用: {exc}']) from exc
            if self.config.automation_path.is_file():
                from ..orchestration.config import load_automation_config
                for profile in load_automation_config(self.config.automation_path).profiles.values():
                    for entry in (*profile.routine,*profile.scheduled):
                        if entry.task==proposed.id:
                            try:
                                main_arguments(proposed,entry.inputs)
                                if hasattr(entry,'complete_when'):validate_complete_when(proposed,entry.complete_when)
                            except ValueError as exc:raise TaskValidationError([f'被执行方案 {profile.id} 引用: {exc}']) from exc

    def workflow_catalog(self):
        output = []
        for entry in self.list_tasks():
            try:
                task = self._cached_definition(self._root(entry['id']) / self.filename)
                for name, workflow in task.workflows.items():
                    output.append({'task': task.id, 'task_name': task.name, 'workflow': name, 'interface': workflow.interface})
            except (ValueError, OSError) as exc:
                output.append({'task': entry['id'], 'error': str(exc)})
        return output

    def preview(self, task_id: str, source_revision: str, yaml_text: str) -> TaskPreview:
        current = self.load(task_id)
        if current.revision != source_revision:
            raise ConflictError("task.yaml 已被外部修改，请重新加载")
        yaml_text=preserve_comments(current.yaml_text,yaml_text)
        root=self._root(task_id)
        yaml_text=reconcile_template_assets(root, yaml_text)
        self._validate(root, yaml_text)
        guard=getattr(self,'mutation_guard',None)
        if guard:guard(task_id,current.raw,strict_load(yaml_text))
        diff = "".join(difflib.unified_diff(current.yaml_text.splitlines(True), yaml_text.splitlines(True),
                                             fromfile="task.yaml（当前）", tofile="task.yaml（新）"))
        return TaskPreview(task_id, source_revision, yaml_text, diff)

    def commit(self, task_id: str, source_revision: str, yaml_text: str, layout: dict[str, Any]) -> TaskDocument:
        with self._write_lock:
            return self._commit(task_id, source_revision, yaml_text, layout)

    def remove_template_asset(self, task_id: str, file: str) -> tuple[TaskDocument, list[str]]:
        """Remove an unreferenced PNG and its template registrations together."""
        with self._write_lock:
            current = self.load(task_id)
            root = self._root(task_id)
            relative = Path(file).as_posix()
            path = (root / relative).resolve()
            try:
                path.relative_to(root)
            except ValueError as exc:
                raise ValueError("素材路径越界") from exc
            if not path.is_file() or path.suffix.lower() != ".png":
                raise FileNotFoundError("素材不存在")
            templates = current.raw.get("templates") or {}
            names = [name for name, value in templates.items() if isinstance(value, dict) and str(value.get("file")) == relative]
            references = self._template_references(current.raw, set(names))
            if references:
                raise ValueError("素材仍被工作流引用：" + "，".join(references))
            raw = strict_load(current.yaml_text) or {}
            for name in names:
                raw.get("templates", {}).pop(name, None)
            layout_path = root / self.layout_filename
            old_layout = layout_path.read_bytes() if layout_path.exists() else None
            try:
                document = self._commit(task_id, current.revision, yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), current.layout)
                path.unlink()
            except Exception:
                (root / self.filename).write_text(current.yaml_text, encoding="utf-8")
                if old_layout is None:
                    layout_path.unlink(missing_ok=True)
                else:
                    layout_path.write_bytes(old_layout)
                raise
            return document, names

    @staticmethod
    def _template_references(raw: dict[str, Any], names: set[str]) -> list[str]:
        if not names:
            return []
        hits: list[str] = []

        def contains(value: Any) -> bool:
            if isinstance(value, dict):
                return any(contains(item) for item in value.values())
            if isinstance(value, list):
                return any(contains(item) for item in value)
            if not isinstance(value, str):
                return False
            return any(re.search(r"(?<![a-zA-Z0-9_-])" + re.escape(name) + r"(?![a-zA-Z0-9_-])", value) for name in names)

        def visit(steps: Any, workflow: str) -> None:
            for node in steps or []:
                if not isinstance(node, dict):
                    continue
                data = {key: value for key, value in node.items() if key not in {"id", "type", "then", "else", "body"}}
                if contains(data):
                    hits.append(workflow + "/" + str(node.get("id", "未命名节点")))
                for child in ("then", "else", "body"):
                    visit(node.get(child), workflow)

        for workflow, definition in (raw.get("workflows") or {}).items():
            visit((definition or {}).get("steps"), str(workflow))
        return hits
    def _commit(self, task_id: str, source_revision: str, yaml_text: str, layout: dict[str, Any]) -> TaskDocument:
        if not isinstance(layout,dict) or set(layout)-{"nodes","viewport","workflow_order","schema_version","task_id","source_revision","categoryColors"}:raise ValueError("布局只允许位置、视口和标签顺序等展示字段")
        if not isinstance(layout.get("nodes",{}),dict):raise ValueError("layout.nodes 必须为映射")
        for node in layout.get("nodes",{}).values():
            if not isinstance(node,dict) or set(node)-{"x","y","position","width","height","color","collapsed","detailsCollapsed","structureCollapsed","collapsedBranches","note","ocr_recipe","swipe_source"}:raise ValueError("节点布局含非法业务字段")
            if 'swipe_source' in node:
                source=node['swipe_source']
                if not isinstance(source,dict) or set(source)!={'file','version'} or not re.fullmatch(r'swipes/[a-z0-9][a-z0-9-]*\.yaml',str(source.get('file',''))) or not re.fullmatch('[0-9a-f]{64}',str(source.get('version',''))):raise ValueError('滑动来源必须是当前文档素材及参数版本')
                if not (self._root(task_id)/source['file']).is_file():raise ValueError('滑动来源素材不存在，请重新选择或解除关联')
            for field in ("detailsCollapsed", "structureCollapsed"):
                if field in node and not isinstance(node[field], bool):raise ValueError("折叠状态必须为布尔值")
            if "collapsedBranches" in node and (not isinstance(node["collapsedBranches"], list) or any(c not in ("then", "else", "body") for c in node["collapsedBranches"])):raise ValueError("折叠分支无效")
            if "color" in node and (not isinstance(node["color"], str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", node["color"])):raise ValueError("节点颜色必须为六位十六进制颜色")
        colors = layout.get("categoryColors", {})
        if not isinstance(colors, dict) or any(not isinstance(c, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", c) for c in colors.values()):raise ValueError("分类颜色必须为六位十六进制颜色")
        preview = self.preview(task_id, source_revision, yaml_text)
        root = self._root(task_id)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = root / ".history" / stamp
        backup.mkdir(parents=True)
        task_path, layout_path = root / self.filename, root / self.layout_filename
        shutil.copy2(task_path, backup / self.filename)
        if layout_path.exists():
            shutil.copy2(layout_path, backup / self.layout_filename)
        layout = dict(layout)
        layout.update({"schema_version": 1, "task_id": task_id, "source_revision": revision(preview.yaml_text)})
        task_temp, layout_temp = root / ("."+self.filename+".tmp"), root / ("."+self.layout_filename+".tmp")
        replaced=False
        try:
            task_temp.write_text(preview.yaml_text, encoding="utf-8")
            layout_temp.write_text(json.dumps(layout, ensure_ascii=False, indent=2), encoding="utf-8")
            TaskDefinitionLoader().load_raw(strict_load(task_temp.read_text(encoding="utf-8")),root,allow_static=self.kind=="task")
            if revision(task_path.read_text(encoding="utf-8")) != source_revision:
                raise ConflictError("写入前检测到外部修改，请重新加载")
            os.replace(task_temp, task_path)
            replaced=True
            os.replace(layout_temp, layout_path)
            self._sig_cache.invalidate()
            return self.load(task_id)
        except Exception:
            if replaced:
                shutil.copy2(backup / self.filename, task_path)
                if (backup / self.layout_filename).exists():
                    shutil.copy2(backup / self.layout_filename, layout_path)
                else:
                    layout_path.unlink(missing_ok=True)
            task_temp.unlink(missing_ok=True)
            layout_temp.unlink(missing_ok=True)
            raise

