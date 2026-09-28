from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from math import ceil, floor
from pathlib import Path
from typing import Callable, Protocol

import cv2
import numpy as np

from ..geometry import PixelRegion


class OcrError(RuntimeError): pass


def preprocess_image(crop: np.ndarray, options: dict | None = None) -> np.ndarray:
    if not crop.size:raise OcrError("OCR 区域为空")
    options=options or {};output=crop
    color=options.get("color_filter") or {}
    if not isinstance(color,dict):raise OcrError("OCR color_filter 必须为对象")
    if color.get("enabled",False):
        try:
            rgb=[int(color[name]) for name in ("r","g","b")]
            if any(type(color[name]) is not int or not 0<=color[name]<=255 for name in ("r","g","b")):
                raise ValueError
            base=int(color.get("tolerance",25))
            if type(color.get("tolerance",25)) is not int or not 0<=base<=255:raise ValueError
            tolerances=[int(color.get(f"tolerance_{name}",base)) for name in ("r","g","b")]
            if any(type(color.get(f"tolerance_{name}",base)) is not int or not 0<=value<=255 for name,value in zip(("r","g","b"),tolerances)):
                raise ValueError
        except (KeyError,TypeError,ValueError) as exc:
            raise OcrError("OCR color_filter 的 RGB 和容差必须为0..255整数") from exc
        if output.ndim != 3 or output.shape[2] != 3:raise OcrError("OCR 颜色过滤需要三通道截图")
        # OpenCV images are BGR; configuration is intentionally RGB.
        target=np.array(rgb[::-1],dtype=np.uint8)
        tolerance=np.array(tolerances,dtype=np.uint8)
        lower=np.maximum(target.astype(np.int16)-tolerance.astype(np.int16),0).astype(np.uint8)
        upper=np.minimum(target.astype(np.int16)+tolerance.astype(np.int16),255).astype(np.uint8)
        mask=cv2.inRange(output,lower,upper)
        output=cv2.bitwise_and(output,output,mask=mask)
    if options.get("grayscale",True) and output.ndim==3:output=cv2.cvtColor(output,cv2.COLOR_BGR2GRAY)
    scale=float(options.get("scale",2))
    if not np.isfinite(scale) or not 0<scale<=16:raise OcrError("OCR scale 必须大于0且不超过16")
    if scale!=1:output=cv2.resize(output,None,fx=scale,fy=scale,interpolation=cv2.INTER_CUBIC)
    threshold=options.get("threshold")
    if threshold not in {None,"","none"}:
        if output.ndim==3:output=cv2.cvtColor(output,cv2.COLOR_BGR2GRAY)
        if threshold=="otsu":_,output=cv2.threshold(output,0,255,cv2.THRESH_BINARY|cv2.THRESH_OTSU)
        else:
            number=int(threshold)
            if not 0<=number<=255:raise OcrError("OCR 二值化阈值必须在0..255")
            _,output=cv2.threshold(output,number,255,cv2.THRESH_BINARY)
    if options.get("invert",False):output=cv2.bitwise_not(output)
    return output


@dataclass(frozen=True)
class OcrResult:
    text: str
    confidence: float


@dataclass(frozen=True)
class OcrBox:
    # 文字块轴对齐矩形（整屏像素）、识别文字与置信度
    bounds: tuple[int, int, int, int]
    text: str
    confidence: float


class OcrService(Protocol):
    def recognize(self, screen: np.ndarray, region: PixelRegion | None = None, preprocess: dict | None = None) -> OcrResult: ...
    def detect_boxes(self, screen: np.ndarray, region: PixelRegion | None = None, preprocess: dict | None = None,
                     min_confidence: float = 0.0) -> list[OcrBox]: ...


class FixedOcrService:
    def __init__(self, values: list[OcrResult] | OcrResult | None = None, boxes: list[OcrBox] | None = None):
        items = [values] if isinstance(values, OcrResult) else list(values or [])
        self.items = deque(items); self.last = items[-1] if items else OcrResult("", 0.0)
        self._boxes = list(boxes or [])

    def recognize(self, screen: np.ndarray, region: PixelRegion | None = None, preprocess: dict | None = None) -> OcrResult:
        if self.items: self.last = self.items.popleft()
        return self.last

    def detect_boxes(self, screen: np.ndarray, region: PixelRegion | None = None, preprocess: dict | None = None,
                     min_confidence: float = 0.0) -> list[OcrBox]:
        # 测试桩：首次返回预设的整批候选，之后返回空（模拟画面已无目标）
        if not self._boxes: return []
        batch, self._boxes = self._boxes, []
        return batch


class RapidOcrService:
    def __init__(self, config_path: Path | None = None, engine_factory: Callable[[Path | None], object] | None = None):
        self.config_path, self.engine_factory, self._engine = config_path, engine_factory or self._default_factory, None

    @staticmethod
    def _default_factory(config_path: Path | None) -> object:
        try: from rapidocr import RapidOCR
        except ImportError as exc: raise OcrError("未安装 OCR 依赖，请执行 uv sync --extra ocr") from exc
        return RapidOCR(config_path=str(config_path)) if config_path else RapidOCR()

    def _get_engine(self):
        if self._engine is None: self._engine = self.engine_factory(self.config_path)
        return self._engine

    @staticmethod
    def _extract(result: object) -> OcrResult:
        txts, scores = getattr(result, "txts", None), getattr(result, "scores", None)
        if txts is not None: return OcrResult(" ".join(map(str, txts)), min(map(float, scores)) if scores is not None and len(scores) else 0.0)
        if isinstance(result, tuple): result = result[0]
        rows = [item for item in (result or []) if isinstance(item, (list, tuple)) and len(item) >= 3]
        return OcrResult(" ".join(str(item[1]) for item in rows), min((float(item[2]) for item in rows), default=0.0))

    def recognize(self, screen: np.ndarray, region: PixelRegion | None = None, preprocess: dict | None = None) -> OcrResult:
        try:
            crop = screen if region is None else screen[region.y:region.y + region.height, region.x:region.x + region.width]
            output=preprocess_image(crop,preprocess)
            return self._extract(self._get_engine()(output))
        except OcrError: raise
        except Exception as exc: raise OcrError(f"OCR 执行失败: {exc}") from exc

    def detect_boxes(self, screen: np.ndarray, region: PixelRegion | None = None, preprocess: dict | None = None,
                     min_confidence: float = 0.0) -> list[OcrBox]:
        try:
            crop = screen if region is None else screen[region.y:region.y + region.height, region.x:region.x + region.width]
            output = preprocess_image(crop, preprocess)
            scale = float((preprocess or {}).get("scale", 2))
            result = self._get_engine()(output)
            boxes = getattr(result, "boxes", None)
            # RapidOCR 3.x：有结果时 boxes 是多元素 ndarray，无结果时为 None/空。
            # 禁止 `if not boxes`：多元素 ndarray 的真值会抛 ambiguous。
            if boxes is None or len(boxes) == 0: return []
            txts = getattr(result, "txts", None)
            scores = getattr(result, "scores", None)
            ox = 0 if region is None else region.x
            oy = 0 if region is None else region.y
            found: list[OcrBox] = []
            for i, points in enumerate(boxes):
                matrix = np.asarray(points, dtype=np.float64)
                cx1 = floor(matrix[:, 0].min() / scale); cy1 = floor(matrix[:, 1].min() / scale)
                cx2 = ceil(matrix[:, 0].max() / scale);  cy2 = ceil(matrix[:, 1].max() / scale)
                confidence = float(scores[i]) if scores is not None and i < len(scores) else 0.0
                if confidence < min_confidence: continue
                text = str(txts[i]) if txts is not None and i < len(txts) else ""
                found.append(OcrBox((cx1 + ox, cy1 + oy, cx2 + ox, cy2 + oy), text, confidence))
            return found
        except OcrError: raise
        except Exception as exc: raise OcrError(f"OCR 检测失败: {exc}") from exc
