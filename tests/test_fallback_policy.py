"""降级策略开关（spec 008 后续）：帧源 / 触控 / 配置读取 / 写回的行为约束。

默认不允许降级（allow_runtime_fallback=False）：高性能方案不可用时直接失败，
不静默回退到 ADB；显式允许降级时才保持原回退行为。
"""
import numpy as np
import pytest
import yaml

from shengshu_bot.config import load_config
from shengshu_bot.device import FakeDevice, FastTouchDevice
from shengshu_bot.frame import OnDemandFrameSource, StreamFrameSource, build_frame_source
from shengshu_bot.touch import TouchUnavailable
from shengshu_bot.workbench.config_writer import write_fallback_policy


# ---- 帧源 build_frame_source ----

def _build_stream(allow_fallback):
    # device 仅在允许降级时被 OnDemand 持有、不立即调用；传 object() 即可
    return build_frame_source(
        object(), frame_mode="stream", adb_path="adb", serial="fake:5554",
        width=720, height=1280, allow_fallback=allow_fallback)


def test_stream_has_no_screencap_fallback_when_disabled():
    source = _build_stream(False)
    try:
        assert isinstance(source, StreamFrameSource)
        assert source._fallback is None
    finally:
        source.close()


def test_stream_has_screencap_fallback_when_enabled():
    source = _build_stream(True)
    try:
        assert isinstance(source, StreamFrameSource)
        assert isinstance(source._fallback, OnDemandFrameSource)
    finally:
        source.close()


# ---- 触控 FastTouchDevice：不允许降级时直接上抛 ----

class _DownBackend:
    def tap(self, x, y):
        raise TouchUnavailable("backend down")

    def swipe(self, x1, y1, x2, y2, duration_ms=500):
        raise TouchUnavailable("backend down")


def _inner():
    return FakeDevice([np.zeros((1280, 720, 3), np.uint8)])


def test_tap_raises_when_fallback_disabled():
    inner, backend = _inner(), _DownBackend()
    with pytest.raises(TouchUnavailable):
        FastTouchDevice(inner, backend, allow_fallback=False).tap(5, 6)
    assert inner.actions == []


def test_swipe_raises_when_fallback_disabled():
    inner, backend = _inner(), _DownBackend()
    with pytest.raises(TouchUnavailable):
        FastTouchDevice(inner, backend, allow_fallback=False).swipe(0, 0, 1, 1, 50)
    assert inner.actions == []


# ---- 配置读取 ----

_BASE_CONFIG = {
    "device": {"serial": "fake:5554", "adb_path": "adb", "width": 720, "height": 1280},
    "game": {"package_name": "com.fake"},
}


def _write_config(tmp_path, extra_device=None):
    data = {"device": {**_BASE_CONFIG["device"], **(extra_device or {})},
            "game": {**_BASE_CONFIG["game"]}}
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_allow_fallback_defaults_false(tmp_path):
    config = load_config(_write_config(tmp_path))
    assert config.allow_runtime_fallback is False
    assert config.config_path is not None


def test_allow_fallback_true(tmp_path):
    config = load_config(_write_config(tmp_path, {"allow_fallback": True}))
    assert config.allow_runtime_fallback is True


def test_allow_fallback_explicit_false(tmp_path):
    config = load_config(_write_config(tmp_path, {"allow_fallback": False}))
    assert config.allow_runtime_fallback is False


# ---- 写回 config（round-trip 保留其余键与注释）----

def test_write_fallback_policy_roundtrip(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        'device:\n  serial: "fake:5554"\n  # 保留注释\n  touch_source: "adb"\n',
        encoding="utf-8")
    write_fallback_policy(path, True)
    text = path.read_text(encoding="utf-8")
    assert "allow_fallback: true" in text
    assert "touch_source" in text
    assert "# 保留注释" in text
    write_fallback_policy(path, False)
    text = path.read_text(encoding="utf-8")
    assert "allow_fallback: false" in text
    assert "touch_source" in text


def test_write_fallback_policy_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        write_fallback_policy(tmp_path / "nope.yaml", True)
