# -*- coding: utf-8 -*-
"""帧源生命周期回归（设备级共享单例，spec008）。

帧源（minicap 进程 + forward）跟随设备、跨 run / 跨账号复用：运行/守护停止都不得关闭
帧源，否则每个 run 都重启 minicap，高频触发"连接中断 / 无 banner"。只有设备切换或工作台
关闭才经 close_shared_frame_source 关闭。
"""
from __future__ import annotations

from types import SimpleNamespace

from shengshu_bot.frame import (
    _SHARED_FRAME_SOURCE_ATTR,
    close_shared_frame_source,
    get_shared_frame_source,
)
from shengshu_bot.workbench.account_daemon import AccountDaemonManager


class _Config:
    accounts_path = "config/accounts.yaml"


class _FakeFrameSource:
    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


class _Preemption:
    def request(self, *args, **kwargs):
        pass


class _Context:
    def __init__(self, frame_source):
        self.frame_source = frame_source
        self.preemption = _Preemption()


def test_account_daemon_stop_keeps_shared_frame_source():
    manager = AccountDaemonManager(_Config(), None, None, None, None)
    frame_source = _FakeFrameSource()
    manager.context = _Context(frame_source)

    manager.stop()

    assert frame_source.closed is False                  # stop 不关闭共享帧源
    assert manager.context.frame_source is frame_source  # 引用保留，下次复用
    assert manager.status == "stopped"


def _make_config():
    return SimpleNamespace(
        frame_source="stream", adb_path="adb", serial="emulator-1",
        width=720, height=1280, stream_assets_path="assets",
        allow_runtime_fallback=False, minicap_jpeg_quality=100)


def test_get_shared_frame_source_is_cached_per_device(monkeypatch):
    from shengshu_bot import frame as frame_mod

    built = []

    def fake_build(device, **kwargs):
        frame_source = _FakeFrameSource()
        built.append(frame_source)
        return frame_source

    monkeypatch.setattr(frame_mod, "build_frame_source", fake_build)
    device = SimpleNamespace()
    config = _make_config()

    first = get_shared_frame_source(device, config=config)
    second = get_shared_frame_source(device, config=config)

    assert first is second
    assert len(built) == 1
    assert getattr(device, _SHARED_FRAME_SOURCE_ATTR) is first


def test_close_shared_frame_source_closes_and_clears(monkeypatch):
    from shengshu_bot import frame as frame_mod

    frame_source = _FakeFrameSource()
    monkeypatch.setattr(frame_mod, "build_frame_source",
                        lambda device, **kwargs: frame_source)
    device = SimpleNamespace()
    config = _make_config()

    obtained = get_shared_frame_source(device, config=config)
    assert obtained is frame_source

    close_shared_frame_source(device)

    assert frame_source.closed is True
    assert getattr(device, _SHARED_FRAME_SOURCE_ATTR) is None
