from types import SimpleNamespace

import numpy as np

from shengshu_bot.ocr import RapidOcrService
from shengshu_bot.ocr.service import preprocess_image


class RecordingEngine:
    def __init__(self):
        self.image = None

    def __call__(self, image):
        self.image = image
        return SimpleNamespace(txts=["剩余次数：2/2"], scores=[0.99])


def test_otsu_converts_color_input_even_when_grayscale_is_false():
    engine = RecordingEngine()
    service = RapidOcrService(engine_factory=lambda _path: engine)
    image = np.zeros((40, 100, 3), dtype=np.uint8)

    result = service.recognize(
        image,
        preprocess={"grayscale": False, "scale": 2, "threshold": "otsu", "invert": True},
    )

    assert result.text == "剩余次数：2/2"
    assert engine.image.ndim == 2
    assert engine.image.dtype == np.uint8


def test_none_threshold_keeps_color_input_when_grayscale_is_false():
    engine = RecordingEngine()
    service = RapidOcrService(engine_factory=lambda _path: engine)
    image = np.zeros((20, 30, 3), dtype=np.uint8)

    service.recognize(
        image,
        preprocess={"grayscale": False, "scale": 1, "threshold": "none", "invert": False},
    )

    assert engine.image.ndim == 3


def test_rgb_color_filter_keeps_only_target_color_with_channel_tolerance():
    image = np.array([[[10, 20, 30], [80, 70, 60], [200, 150, 40]]], dtype=np.uint8)
    # Input is BGR; target below is RGB=(40,150,200), matching the last pixel.
    output = preprocess_image(image, {"grayscale": False, "scale": 1, "threshold": "none", "color_filter": {
        "enabled": True, "r": 40, "g": 150, "b": 200, "tolerance": 0,
    }})
    assert tuple(output[0, 2]) == (200, 150, 40)
    assert tuple(output[0, 0]) == (0, 0, 0)
    assert tuple(output[0, 1]) == (0, 0, 0)
