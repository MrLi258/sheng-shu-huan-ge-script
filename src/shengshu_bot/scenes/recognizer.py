from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

from ..geometry import NormalizedRegion
from ..vision import TemplateSpec, VisionEngine
from .loader import SceneCatalog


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
    def __init__(self, vision: VisionEngine, catalog: SceneCatalog, width: int = 720, height: int = 1280):
        self.vision, self.catalog, self.width, self.height = vision, catalog, width, height

    def recognize(self, screen: np.ndarray, diagnostic_directory: Path | None = None) -> SceneObservation:
        matched: dict[str, float] = {}
        for scene in self.catalog.scenes.values():
            scores = []
            for index, anchor in enumerate(scene.anchors):
                if anchor.region:
                    r = anchor.region; region = NormalizedRegion(r.x/self.width, r.y/self.height, (r.x+r.width)/self.width, (r.y+r.height)/self.height)
                else: region = NormalizedRegion(0,0,1,1)
                result = self.vision.match(screen, TemplateSpec(f"{scene.id}:{index}", anchor.file, scene.id, region, anchor.threshold))
                if result is None: break
                scores.append(result.confidence)
            if len(scores) == len(scene.anchors): matched[scene.id] = min(scores)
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
        return SceneObservation(candidates[0].id if candidates else None, tuple(candidates), ambiguous, diagnostic)

    def contains(self, screen: np.ndarray, scene_id: str) -> bool:
        observation = self.recognize(screen)
        return any(scene_id in candidate.path for candidate in observation.candidates)
