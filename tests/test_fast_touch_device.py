"""spec 008 US1：FastTouchDevice 三分支真值表与委托。"""
import numpy as np
import pytest

from shengshu_bot.device import FakeDevice, FastTouchDevice
from shengshu_bot.touch import TouchInjectionError, TouchUnavailable


class _ScriptedBackend:
    def __init__(self, mode="ok"):
        self.mode = mode
        self.taps = []
        self.swipes = []
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def close(self, timeout=5.0):
        self.closed = True

    def tap(self, x, y):
        self.taps.append((x, y))
        if self.mode == "unavailable":
            raise TouchUnavailable("backend down")
        if self.mode == "injection":
            raise TouchInjectionError("mid-write reset")

    def swipe(self, x1, y1, x2, y2, duration_ms=500):
        self.swipes.append((x1, y1, x2, y2, duration_ms))
        if self.mode == "unavailable":
            raise TouchUnavailable("backend down")
        if self.mode == "injection":
            raise TouchInjectionError("mid-write reset")


def _inner():
    return FakeDevice([np.zeros((1280, 720, 3), np.uint8)])


def test_case_a_backend_healthy_single_injection():
    inner, backend = _inner(), _ScriptedBackend("ok")
    FastTouchDevice(inner, backend).tap(10, 20)
    assert backend.taps == [(10, 20)]
    assert inner.actions == []


def test_case_b_unavailable_falls_back_single_injection():
    inner, backend = _inner(), _ScriptedBackend("unavailable")
    FastTouchDevice(inner, backend, allow_fallback=True).tap(10, 20)
    assert backend.taps == [(10, 20)]
    assert inner.actions == [("tap", 10, 20)]


def test_case_c_injection_uncertain_no_second_injection():
    inner, backend = _inner(), _ScriptedBackend("injection")
    with pytest.raises(TouchInjectionError):
        FastTouchDevice(inner, backend).tap(10, 20)
    assert inner.actions == []


def test_backend_none_delegates():
    inner = _inner()
    FastTouchDevice(inner).tap(1, 2)
    assert inner.actions == [("tap", 1, 2)]


def test_swipe_falls_back_when_unavailable():
    inner, backend = _inner(), _ScriptedBackend("unavailable")
    FastTouchDevice(inner, backend, allow_fallback=True).swipe(0, 0, 10, 10, 100)
    assert inner.actions == [("swipe", 0, 0, 10, 10, 100)]


def test_non_touch_methods_delegate():
    inner, backend = _inner(), _ScriptedBackend("ok")
    dev = FastTouchDevice(inner, backend)
    assert dev.screenshot().shape == (1280, 720, 3)
    dev.start_app("pkg")
    assert inner.actions == [("start", "pkg", None)]


def test_lifecycle_starts_and_closes_backend():
    inner, backend = _inner(), _ScriptedBackend("ok")
    dev = FastTouchDevice(inner, backend)
    dev.start()
    assert backend.started
    dev.close()
    assert backend.closed
