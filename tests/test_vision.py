from pathlib import Path

import cv2
import numpy as np
import pytest

from shengshu_bot.geometry import NormalizedRegion
from shengshu_bot.vision import TemplateSpec, VisionEngine, VisionError


def patterned_template() -> np.ndarray:
    image = np.zeros((30, 40, 3), dtype=np.uint8)
    cv2.rectangle(image, (2, 2), (37, 27), (40, 180, 240), 2)
    cv2.line(image, (3, 25), (35, 4), (220, 30, 80), 3)
    return image


def test_template_match_in_limited_region(tmp_path: Path):
    screen = np.zeros((1280, 720, 3), dtype=np.uint8)
    template = patterned_template()
    screen[300:330, 500:540] = template
    path = tmp_path / "target.png"
    cv2.imwrite(str(path), template)
    spec = TemplateSpec("target", path, "home", NormalizedRegion(0.5, 0.1, 0.9, 0.5), 0.9)
    match = VisionEngine().match(screen, spec)
    assert match is not None
    assert match.center == (520, 315)
    assert match.bounds == (500, 300, 540, 330)


def test_wrong_resolution_is_rejected(tmp_path: Path):
    path = tmp_path / "target.png"
    cv2.imwrite(str(path), patterned_template())
    with pytest.raises(VisionError, match="Expected 720x1280"):
        VisionEngine().match(np.zeros((600, 800, 3), dtype=np.uint8), TemplateSpec("x", path, "home"))


def test_in_memory_match_returns_candidates_and_best_below_threshold():
    screen=np.zeros((1280,720,3),dtype=np.uint8);template=patterned_template()
    screen[100:130,200:240]=template
    matches,best=VisionEngine().find_all_arrays(screen,template,(0,0,720,1280),.97)
    assert matches[0].bounds==(200,100,240,130) and best is not None and best>=.99
    altered=template.copy();altered[:]=255
    matches,best=VisionEngine().find_all_arrays(screen,altered,(0,0,720,1280),1)
    assert matches==[] and best is not None and best<1


def test_region_coordinate_conversion_and_validation():
    assert NormalizedRegion(0.25, 0.25, 0.75, 0.75).pixels(720, 1280) == (180, 320, 540, 960)
    assert NormalizedRegion(258 / 720, 942 / 1280, 460 / 720, 999 / 1280).pixels(720, 1280) == (258, 942, 460, 999)
    with pytest.raises(ValueError):
        NormalizedRegion(0.8, 0, 0.2, 1).pixels(720, 1280)
