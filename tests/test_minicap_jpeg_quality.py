# -*- coding: utf-8 -*-
"""minicap 启动命令 JPEG 质量（-Q）回归（spec008）。

默认 -Q 100（近无损），与 ADB screencap 颜色对齐；越界值钳制到 1-100。
"""
from __future__ import annotations

import subprocess

from shengshu_bot.frame import StreamFrameSource

WIDTH, HEIGHT = 720, 1280


def _start_command(monkeypatch, quality):
    source = StreamFrameSource(
        "adb", "emulator-test", WIDTH, HEIGHT,
        fallback=None, auto_deploy=False, jpeg_quality=quality)
    captured = {}

    class FakePopen:
        def __init__(self, args, **kwargs):
            captured["args"] = args

        def poll(self):
            return None

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    monkeypatch.setattr(source, "_adb", lambda *a, **k: None)
    source._ensure_server()
    return captured["args"][-1]


def test_minicap_command_includes_jpeg_quality(monkeypatch):
    assert "-Q 95" in _start_command(monkeypatch, 95)
    assert "-Q 100" in _start_command(monkeypatch, 100)


def test_minicap_command_clamps_jpeg_quality(monkeypatch):
    assert "-Q 100" in _start_command(monkeypatch, 150)
    assert "-Q 1" in _start_command(monkeypatch, 0)
