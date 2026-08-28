from pathlib import Path

import cv2
import numpy as np
import pytest
import yaml

from shengshu_bot.collector import CaptureSelection, expanded_region, save_capture, validate_selection
from shengshu_bot.models import PageState


def test_expanded_region_clamps_to_screen():
    assert expanded_region((10, 20, 100, 200), 80, 720, 1280) == [0, 0, 0.25, 0.21875]


def test_save_capture_generates_image_metadata_and_full_screen(tmp_path: Path):
    screen = np.zeros((1280, 720, 3), dtype=np.uint8)
    screen[200:260, 100:180] = (10, 120, 240)
    selection = CaptureSelection("signin-claim", PageState.SIGNIN_AVAILABLE, (100, 200, 180, 260), 40, 0.9)
    image, metadata, full = save_capture(screen, selection, tmp_path / "templates", tmp_path / "captures")
    assert cv2.imread(str(image)).shape[:2] == (60, 80)
    assert cv2.imread(str(full)).shape[:2] == (1280, 720)
    data = yaml.safe_load(metadata.read_text(encoding="utf-8"))
    assert data["state"] == "signin_available"
    assert data["region"] == pytest.approx([60 / 720, 160 / 1280, 220 / 720, 300 / 1280])


@pytest.mark.parametrize("selection", [
    CaptureSelection("bad name", PageState.HOME, (1, 1, 2, 2)),
    CaptureSelection("ok", PageState.HOME, (20, 20, 10, 30)),
    CaptureSelection("ok", PageState.HOME, (1, 1, 2, 2), -1),
    CaptureSelection("ok", PageState.HOME, (1, 1, 2, 2), 1, 1.1),
])
def test_invalid_selection_is_rejected(selection):
    with pytest.raises(ValueError):
        validate_selection(selection, 720, 1280)

