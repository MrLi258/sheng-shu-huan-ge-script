from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import yaml
from ..yaml_validation import strict_load

from ..geometry import PixelRegion


class SceneError(ValueError): pass


def scene_manifest_paths(root: Path):
    return (path for path in root.rglob('scene.yaml') if '.history' not in path.relative_to(root).parts)


@dataclass(frozen=True)
class SceneAnchor:
    file: Path | None
    threshold: float = .86
    region: PixelRegion | None = None
    ocr: object | None = None


@dataclass(frozen=True)
class SceneDefinition:
    id: str
    name: str
    parent: str | None
    anchors: tuple[SceneAnchor, ...]
    return_workflow: str | None = None
    route_task: "TaskDefinition | None" = None
    anchor_mode: str = "all"


@dataclass(frozen=True)
class SceneCatalog:
    scenes: dict[str, SceneDefinition]

    def ancestors(self, scene_id: str) -> tuple[str, ...]:
        result = []; current = self.scenes[scene_id]
        while current.parent:
            result.append(current.parent); current = self.scenes[current.parent]
        return tuple(result)


class SceneLoader:
    def load(self, root: Path, *, allow_drafts: bool = False) -> SceneCatalog:
        scenes: dict[str, SceneDefinition] = {}
        for path in scene_manifest_paths(root):
            if not path.resolve().is_relative_to(root.resolve()):raise SceneError('Scene 清单路径越界')
            raw = strict_load(path.read_text(encoding="utf-8")) or {}
            if raw.get("schema_version") != 2: raise SceneError(f"{path}: schema_version 必须为 2")
            scene_id, name, parent = str(raw.get("id", "")), str(raw.get("name", "")).strip(), raw.get("parent")
            if not scene_id or scene_id in scenes or not name: raise SceneError(f"{path}: 场景 ID/名称无效或重复")
            anchors = []
            for item in raw.get("anchors") or []:
                if isinstance(item,dict) and item.get('ocr'):
                    recipe_id=str(item['ocr']); recipe_path=path.parent/'ocr'/f'{recipe_id}.yaml'
                    if not recipe_path.is_file(): raise SceneError(f"{path}: OCR 锚点配方不存在: {recipe_id}")
                    from ..workflow import TaskDefinitionLoader
                    recipe=TaskDefinitionLoader().load_file(recipe_path); steps=recipe.workflows.get('main').steps if recipe.workflows.get('main') else ()
                    ocr=next((x for x in steps if x.type=='ocr'),None); regex=next((x for x in steps if x.type=='regex'),None)
                    if not ocr or not ocr.data.get('region') or not regex: raise SceneError(f"{path}: OCR 锚点配方必须包含固定区域 OCR 和 Regex")
                    condition=str(item.get('condition','accepted and matched'))
                    if not set(condition.replace('and',' ').replace('or',' ').replace('not',' ').split()) <= {'accepted','matched'}: raise SceneError(f"{path}: OCR 锚点条件无效")
                    anchors.append(SceneAnchor(None,float(ocr.data.get('minimum_confidence',.8)),ocr.data['region'],(ocr,regex,condition))); continue
                file = (path.parent / str(item.get("file", ""))).resolve()
                try: file.relative_to(path.parent.resolve())
                except ValueError: raise SceneError(f"{path}: anchor 越出场景目录")
                if not file.is_file(): raise SceneError(f"{path}: anchor 不存在: {file}")
                region_raw = item.get("region")
                region = PixelRegion(int(region_raw["x"]), int(region_raw["y"]), int(region_raw["width"]), int(region_raw["height"])) if region_raw else None
                anchors.append(SceneAnchor(file, float(item.get("threshold", .86)), region, None))
            if not anchors and not allow_drafts: raise SceneError(f"{path}: anchors 不能为空")
            route_path = path.parent / "workflows.yaml"
            route_task = None
            if route_path.is_file():
                if not route_path.resolve().is_relative_to(path.parent.resolve()):raise SceneError('Scene 返回流程路径越界')
                from ..workflow import TaskDefinitionLoader
                route_task = TaskDefinitionLoader().load_file(route_path)
            anchor_mode=str(raw.get('anchor_mode','all')).lower()
            if anchor_mode not in {'all','any'}:raise SceneError(f'{path}: anchor_mode 必须为 all 或 any')
            scenes[scene_id] = SceneDefinition(scene_id,name,str(parent) if parent else None,tuple(anchors),raw.get('return_workflow'),route_task,anchor_mode)
        for scene in scenes.values():
            if scene.parent and scene.parent not in scenes: raise SceneError(f"场景 {scene.id} 父场景不存在: {scene.parent}")
            visited = {scene.id}; current = scene
            for _ in range(16):
                if not current.parent: break
                if current.parent in visited: raise SceneError(f"场景父关系成环: {scene.id}")
                visited.add(current.parent); current = scenes[current.parent]
            else: raise SceneError(f"场景层级超过 16: {scene.id}")
        return SceneCatalog(scenes)


if TYPE_CHECKING:
    from ..workflow import TaskDefinition
