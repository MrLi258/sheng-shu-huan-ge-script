from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import re

from ..geometry import NormalizedRegion
from ..vision import TemplateSpec, VisionEngine
from .loader import SceneCatalog, SceneLoader, SceneError


@dataclass(frozen=True)
class SceneCandidate:
    id: str
    score: float
    path: tuple[str, ...]


@dataclass(frozen=True)
class SceneObservation:
    primary: str | None
    candidates: tuple[SceneCandidate, ...]
    ambiguous: bool
    diagnostic: Path | None = None


class SceneRecognizer:
    def __init__(self, vision: VisionEngine, catalog: SceneCatalog | Path, width: int = 720, height: int = 1280, ocr_service=None):
        self.vision, self.width, self.height, self.ocr_service = vision, width, height, ocr_service
        self._root = catalog if isinstance(catalog, Path) else None
        self.loaded_catalog = None if self._root is not None else catalog

    @property
    def catalog(self) -> SceneCatalog:
        if self.loaded_catalog is None:
            self.loaded_catalog = SceneLoader().load(self._root)
        return self.loaded_catalog

    def recognize(self, screen: np.ndarray, diagnostic_directory: Path | None = None) -> SceneObservation:
        return self.recognize_detailed(screen, diagnostic_directory)["observation"]

    def recognize_detailed(self, screen: np.ndarray, diagnostic_directory: Path | None = None) -> dict:
        matched: dict[str, float] = {}
        details: dict[str, list[dict]] = {}
        for scene in self.catalog.scenes.values():
            if not scene.anchors:
                raise SceneError(f"{scene.id}: 草稿缺少识别锚点，不能参与场景识别")
            scores = []
            anchor_details=[]
            for index, anchor in enumerate(scene.anchors):
                if anchor.ocr:
                    ocr,regex,condition=anchor.ocr
                    try:
                        if self.ocr_service is None: raise RuntimeError('未配置 OCR 服务')
                        result=self.ocr_service.recognize(screen,ocr.data['region'],ocr.data.get('preprocess') or {})
                        values={'accepted':result.confidence>=float(ocr.data.get('minimum_confidence',.8)),'matched':bool(re.search(str(regex.data.get('pattern','')),result.text))}
                        passed=eval(condition,{'__builtins__':{}},values)
                    except Exception as exc:
                        passed=False; result=None; error=str(exc)
                    else: error=None
                    if passed:scores.append(float(result.confidence))
                    anchor_details.append({'index':index,'ocr':True,'recipe':getattr(ocr,'id',None),'condition':condition,'text':result.text if result else None,'accepted':values.get('accepted') if result else None,'regex_matched':values.get('matched') if result else None,'matched':passed,'confidence':result.confidence if result else None,'error':error})
                    if not passed and scene.anchor_mode=='all': break
                    continue
                if anchor.region:
                    r = anchor.region; region = NormalizedRegion(r.x/self.width, r.y/self.height, (r.x+r.width)/self.width, (r.y+r.height)/self.height)
                else: region = NormalizedRegion(0,0,1,1)
                result = self.vision.match(screen, TemplateSpec(f"{scene.id}:{index}", anchor.file, scene.id, region, anchor.threshold))
                if result is not None:
                    scores.append(result.confidence)
                anchor_details.append({"index":index,"file":anchor.file.name,"threshold":anchor.threshold,"search_region":([anchor.region.x,anchor.region.y,anchor.region.x+anchor.region.width,anchor.region.y+anchor.region.height] if anchor.region else [0,0,self.width,self.height]),"matched":result is not None,"confidence":result.confidence if result else None,"rectangle":list(result.bounds) if result else None})
                if result is None and scene.anchor_mode=='all':
                    break
            details[scene.id]=anchor_details
            if scores and (scene.anchor_mode=='any' or len(scores)==len(scene.anchors)):
                matched[scene.id]=min(scores) if scene.anchor_mode=='all' else max(scores)
        leaves = [sid for sid in matched if not any(other != sid and sid in self.catalog.ancestors(other) for other in matched)]
        candidates = []
        for sid in leaves:
            chain = tuple(reversed(self.catalog.ancestors(sid))) + (sid,)
            candidates.append(SceneCandidate(sid, matched[sid], chain))
        candidates.sort(key=lambda item: (-item.score, -len(item.path), item.id))
        ambiguous = len(candidates) > 1; diagnostic = None
        if ambiguous and diagnostic_directory:
            diagnostic_directory.mkdir(parents=True, exist_ok=True)
            diagnostic = diagnostic_directory / f"{datetime.now():%Y%m%d-%H%M%S}-scene-ambiguous.png"
            cv2.imwrite(str(diagnostic), screen)
            diagnostic.with_suffix(".txt").write_text("\n".join(f"{x.id}: {x.score:.4f} {' > '.join(x.path)}" for x in candidates[:3]), encoding="utf-8")
        return {"observation":SceneObservation(candidates[0].id if candidates else None, tuple(candidates), ambiguous, diagnostic),"details":details}

    def scene_is(self, screen: np.ndarray, scene_id: str) -> bool:
        observation = self.recognize(screen)
        return not observation.ambiguous and observation.primary == scene_id
