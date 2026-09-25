# -*- coding: utf-8 -*-
"""帧源生命周期回归：运行/守护停止后帧源必须被关闭并把引用重置为 None。

否则下次运行的 `if context.frame_source is None` 守卫失效，会复用已 STOPPED 的死帧源，
表现为"运行中断后再次启动连不上帧流，只有重启工作台才恢复"。
"""
from __future__ import annotations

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
    def __init__(self):
        self.frame_source = _FakeFrameSource()
        self.preemption = _Preemption()


def test_account_daemon_stop_closes_and_clears_frame_source():
    manager = AccountDaemonManager(_Config(), None, None, None, None)
    context = _Context()
    frame_source = context.frame_source
    manager.context = context

    manager.stop()

    assert frame_source.closed is True        # 帧源确实被关闭
    assert context.frame_source is None       # 引用重置：下次运行守卫会重建
    assert manager.status == "stopped"
