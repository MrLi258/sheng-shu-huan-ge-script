"""spec 008 US1 触控通道分阶段验证脚本。

阶段：
  handshake  真机：部署 MaaTouch、读取握手能力后关闭（不点击）。
  actions    真机：在安全点测量 tap/swipe 注入延迟（会真实点击，需 --yes 确认）。
  fallback   纯逻辑：后端写入前不可用 → FastTouchDevice 回退 inner，且仅注入一次。
  uncertain  纯逻辑：后端写入中途失败 → 抛 TouchInjectionError，inner 不被调用（不重复注入）。

示例：
  uv run python scripts/verify_touch.py handshake --serial emulator-5556
  uv run python scripts/verify_touch.py actions --serial emulator-5556 --yes
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# 允许在未安装包时直接运行
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np

from shengshu_bot.device import FakeDevice, FastTouchDevice
from shengshu_bot.touch import (
    MaaTouchBackend,
    TouchInjectionError,
    TouchUnavailable,
)


def _backend(serial: str, adb: str, assets: str) -> MaaTouchBackend:
    return MaaTouchBackend(serial, adb, assets_dir=assets)


def stage_handshake(args: argparse.Namespace) -> dict:
    backend = _backend(args.serial, args.adb, args.assets).start()
    try:
        health = backend.health()
        cap = backend._cap
        return {
            "stage": "handshake", "state": health.state, "connected": health.connected,
            "cap": {"max_contacts": cap.max_contacts, "max_x": cap.max_x,
                    "max_y": cap.max_y, "max_pressure": cap.max_pressure},
        }
    finally:
        backend.close()


def stage_actions(args: argparse.Namespace) -> dict:
    if not args.yes:
        return {"stage": "actions", "skipped": "需要 --yes 确认当前界面可安全点击"}
    backend = _backend(args.serial, args.adb, args.assets).start()
    try:
        x, y = args.x, args.y
        t0 = time.perf_counter()
        backend.tap(x, y)
        tap_ms = (time.perf_counter() - t0) * 1000.0
        sx = min(719, x + 100)
        t0 = time.perf_counter()
        backend.swipe(x, y, sx, y, 300)
        swipe_ms = (time.perf_counter() - t0) * 1000.0
        return {"stage": "actions", "tap_ms": round(tap_ms, 2),
                "swipe_ms": round(swipe_ms, 2)}
    finally:
        backend.close()


class _ScriptedBackend:
    def __init__(self, mode: str):
        self.mode = mode
        self.attempts = 0

    def tap(self, x, y):
        self.attempts += 1
        if self.mode == "unavailable":
            raise TouchUnavailable("backend down")
        if self.mode == "uncertain":
            raise TouchInjectionError("mid-write reset")

    def swipe(self, *args):
        self.attempts += 1
        if self.mode == "unavailable":
            raise TouchUnavailable("backend down")
        if self.mode == "uncertain":
            raise TouchInjectionError("mid-write reset")


def _inner() -> FakeDevice:
    return FakeDevice([np.zeros((1280, 720, 3), np.uint8)])


def stage_fallback(args: argparse.Namespace) -> dict:
    inner = _inner()
    FastTouchDevice(inner, _ScriptedBackend("unavailable")).tap(10, 10)
    passed = inner.actions == [("tap", 10, 10)]
    return {"stage": "fallback", "inner_taps": len(inner.actions), "pass": passed}


def stage_uncertain(args: argparse.Namespace) -> dict:
    inner = _inner()
    raised = False
    try:
        FastTouchDevice(inner, _ScriptedBackend("uncertain")).tap(10, 10)
    except TouchInjectionError:
        raised = True
    passed = raised and inner.actions == []
    return {"stage": "uncertain", "raised": raised,
            "inner_taps": len(inner.actions), "pass": passed}


STAGES = {
    "handshake": stage_handshake,
    "actions": stage_actions,
    "fallback": stage_fallback,
    "uncertain": stage_uncertain,
}


def main() -> int:
    parser = argparse.ArgumentParser(description="spec 008 触控通道验证")
    parser.add_argument("stage", choices=sorted(STAGES))
    parser.add_argument("--serial", default="emulator-5554")
    parser.add_argument("--adb", default="adb")
    parser.add_argument("--assets", default="assets/runtime/maatouch")
    parser.add_argument("--x", type=int, default=360)
    parser.add_argument("--y", type=int, default=640)
    parser.add_argument("--yes", action="store_true", help="确认 actions 阶段可真实点击")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    result = STAGES[args.stage](args)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for key, value in result.items():
            print(f"{key}: {value}")
    return 0 if result.get("pass", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
