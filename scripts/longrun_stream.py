"""spec 007 M5② 常驻帧流长稳 benchmark（生产 StreamFrameSource，只读不点击）。

在真机/模拟器上连续运行 minicap 帧流，统计：有效 fps、帧间隔 p50/p95/max、
>1s 卡顿次数与画面无更新总时长（断流率）、坏帧、重连、screencap 降级次数，
以及帧源事件（connected/reconnecting/fallback）计数——验证取帧通道不再长阻塞。

用法（仓库根目录，模拟器停在主城；只读、不点击）：

    uv run python scripts/longrun_stream.py --serial emulator-5554 \
        --adb-path D:/software/LDPlayer9/adb.exe --duration 1800 --json
    # 短验证
    uv run python scripts/longrun_stream.py --serial emulator-5554 --duration 90 --progress 30

数据仅在真机实测后回填 specs/007-popup-realtime-detection/benchmark-baseline.md。
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path

from shengshu_bot.device import AdbDevice, SynchronizedDevice
from shengshu_bot.frame import build_frame_source


class CollectSink:
    """收集帧源事件计数与最近事件，验证可观测性（M5⑤）。"""

    def __init__(self):
        self.counts: dict[str, int] = {}
        self.recent: list[tuple[str, str, str]] = []
        self.lock = threading.Lock()

    def publish(self, event, **payload):
        with self.lock:
            self.counts[event] = self.counts.get(event, 0) + 1
            self.recent.append((time.strftime("%H:%M:%S"), event,
                                str(payload.get("message", ""))[:120]))
            self.recent = self.recent[-50:]


def run(serial, adb_path, duration, progress, width, height, assets, as_json):
    device = SynchronizedDevice(AdbDevice(serial, adb_path))
    sink = CollectSink()
    fs = build_frame_source(
        device, frame_mode="stream", adb_path=adb_path, serial=serial,
        width=width, height=height, assets_dir=assets, event_sink=sink)
    start_wall = time.monotonic()
    next_progress = start_wall + progress
    try:
        while time.monotonic() - start_wall < duration:
            time.sleep(min(1.0, max(0.05, next_progress - time.monotonic())))
            now = time.monotonic()
            if now >= next_progress:
                h = fs.health()
                elapsed = int(now - start_wall)
                print(f"[{elapsed}s] state={h.state} frames={h.frames_received} "
                      f"bad={h.bad_frames} reconnects={h.reconnects} "
                      f"fallback={h.fallback_count}", file=sys.stderr, flush=True)
                next_progress += progress

        wall = time.monotonic() - start_wall
        h = fs.health()
        ft = fs.frame_timing()
        st = fs.stats()
        report = {
            "serial": serial,
            "duration_seconds": round(wall, 1),
            "final_state": h.state,
            "frames_received": h.frames_received,
            "bad_frames": h.bad_frames,
            "reconnects": h.reconnects,
            "fallback_captures": h.fallback_count,
            "effective_fps": round(h.frames_received / max(wall, 1e-6), 1),
            "frame_interval": ft,
            "gap_ratio": round(ft["gap_seconds"] / max(wall, 1e-6), 5),
            "last_frame_age_ms": round(st.last_frame_age_ms, 1),
            "event_counts": dict(sink.counts),
            "recent_events": sink.recent,
        }
        if as_json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            iv = report["frame_interval"]
            print("---- 长稳汇总 ----")
            print(f"时长={report['duration_seconds']}s state={report['final_state']} "
                  f"fps={report['effective_fps']} 帧={report['frames_received']} "
                  f"坏帧={report['bad_frames']}")
            print(f"帧间隔 p50={iv['p50_ms']}ms p95={iv['p95_ms']}ms "
                  f"max={iv['max_ms']}ms")
            print(f"卡顿(>1s)={iv['gaps_over_1s']} 无更新={iv['gap_seconds']}s "
                  f"断流率={report['gap_ratio']}")
            print(f"重连={report['reconnects']} 降级={report['fallback_captures']} "
                  f"最后帧龄={report['last_frame_age_ms']}ms")
            print(f"事件计数={report['event_counts']}")
        return report
    finally:
        fs.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="minicap 常驻帧流长稳 benchmark（spec 007 M5）")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--adb-path", default="adb")
    parser.add_argument("--duration", type=float, default=1800.0, help="运行秒数（默认 1800=30 分钟）")
    parser.add_argument("--progress", type=float, default=60.0, help="进度打印间隔秒")
    parser.add_argument("--width", type=int, default=720)
    parser.add_argument("--height", type=int, default=1280)
    parser.add_argument("--assets", default="assets/runtime/minicap")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    run(args.serial, args.adb_path, args.duration, args.progress,
        args.width, args.height, args.assets, args.json)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
