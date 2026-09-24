"""VisionEngine 模板缓存测试（spec 007，契约 C4 / D5）。"""
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from shengshu_bot.vision import TemplateSpec, VisionEngine

SCREEN_SIZE = (1280, 720)  # height, width


def _screen_with(template: np.ndarray, at=(100, 200)):
    """720x1280 黑底，在 (x, y) 贴入模板。"""
    screen = np.zeros((*SCREEN_SIZE, 3), dtype=np.uint8)
    x, y = at
    h, w = template.shape[:2]
    screen[y:y + h, x:x + w] = template
    return screen


def _write_template(tmp_path: Path, color=(40, 200, 90), size=40, name="tpl.png"):
    template = np.full((size, size, 3), color, dtype=np.uint8)
    path = tmp_path / name
    cv2.imwrite(str(path), template)
    return path, template


def _spec(path: Path) -> TemplateSpec:
    return TemplateSpec(name="t", file=path, state="t")


def test_match_reads_template_from_disk_only_once(tmp_path):
    path, template = _write_template(tmp_path)
    screen = _screen_with(template)
    engine = VisionEngine()
    with patch("shengshu_bot.vision.cv2.imread", wraps=cv2.imread) as imread:
        assert engine.match(screen, _spec(path)) is not None
        assert engine.match(screen, _spec(path)) is not None
        assert engine.match(screen, _spec(path)) is not None
    assert imread.call_count == 1


def test_cache_reloads_when_mtime_changes(tmp_path):
    path, template = _write_template(tmp_path, color=(40, 200, 90))
    engine = VisionEngine()
    screen = _screen_with(template)
    with patch("shengshu_bot.vision.cv2.imread", wraps=cv2.imread) as imread:
        engine.match(screen, _spec(path))
        assert imread.call_count == 1
        # 覆写为另一颜色的模板，并把 mtime 显式推向未来
        new_template = np.full((40, 40, 3), (200, 60, 60), dtype=np.uint8)
        cv2.imwrite(str(path), new_template)
        future = path.stat().st_mtime + 10
        import os
        os.utime(path, (future, future))
        changed_screen = _screen_with(new_template)
        engine.match(changed_screen, _spec(path))
        assert imread.call_count == 2


def test_invalidate_all_clears_cache(tmp_path):
    path, template = _write_template(tmp_path)
    screen = _screen_with(template)
    engine = VisionEngine()
    with patch("shengshu_bot.vision.cv2.imread", wraps=cv2.imread) as imread:
        engine.match(screen, _spec(path))
        engine.invalidate_template_cache()
        engine.match(screen, _spec(path))
    assert imread.call_count == 2


def test_invalidate_single_path_clears_only_one(tmp_path):
    path_a, tpl_a = _write_template(tmp_path, color=(1, 2, 3), name="a.png")
    path_b, tpl_b = _write_template(tmp_path, color=(4, 5, 6), name="b.png")
    engine = VisionEngine()
    with patch("shengshu_bot.vision.cv2.imread", wraps=cv2.imread) as imread:
        engine.match(_screen_with(tpl_a, at=(10, 10)), _spec(path_a))
        engine.match(_screen_with(tpl_b, at=(50, 50)), _spec(path_b))
        assert imread.call_count == 2
        engine.invalidate_template_cache(path_a)
        engine.match(_screen_with(tpl_a, at=(10, 10)), _spec(path_a))
        engine.match(_screen_with(tpl_b, at=(50, 50)), _spec(path_b))
        # 仅 a 重读，b 仍命中缓存
        assert imread.call_count == 3


def test_missing_template_raises_vision_error():
    engine = VisionEngine()
    screen = np.zeros((*SCREEN_SIZE, 3), dtype=np.uint8)
    spec = TemplateSpec(name="missing", file=Path("does-not-exist.png"), state="x")
    with patch("shengshu_bot.vision.cv2.imread", return_value=None):
        try:
            engine.match(screen, spec)
        except Exception as exc:
            assert "Cannot read template" in str(exc)
        else:
            raise AssertionError("missing template must raise")
