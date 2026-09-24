"""spec 007 M5③ 帧流断连恢复验证（生产 StreamFrameSource，真机/模拟器）。

主动 kill 设备端 minicap 进程模拟帧流崩溃，验证：
1. 接收线程检测连接关闭 → 进入 reconnecting → 指数退避后自动重连恢复 healthy；
2. 重连等待期间 capture() 自动降级 screencap（fallback）兜底，不抛异常；
3. 事件经 sink 上报 stream-reconnecting / stream-connected / frame-fallback。

用法（仓库根目录）：

    uv run python scripts/recovery_stream.py --serial emulator-5556 \
        --adb-path D:/software/LDPlayer9/adb.exe
"""
from __future__ import annotations

import argparse
import json
import subprocess
import threading
import time

from shengshu_bot.device import AdbDevice, SynchronizedDevice
from shengshu_bot.frame import build_frame_source, STREAM_STATE_HEALTHY


class CollectSink:
    def __init__(self):
        self.counts: dict[str, int] = {}
        self.recent: list[tuple[str, str, str]] = []
        self.lock = threading.Lock()

    def publish(self, event, **payload):
        with self.lock:
            self.counts[event] = self.counts.get(event, 0) + 1
            self.recent.append((time.strftime("%H:%M:%S"), event,
                                str(payload.get("message", ""))[:140]))
            self.recent = self.recent[-50:]


def wait_state(fs, target, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if fs.health().state == target:
            return True
        time.sleep(0.25)
    return False


def run(serial, adb_path, width, height, assets):
    device = SynchronizedDevice(AdbDevice(serial, adb_path))
    sink = CollectSink()
    fs = build_frame_source(
        device, frame_mode="stream", adb_path=adb_path, serial=serial,
        width=width, height=height, assets_dir=assets, event_sink=sink)
    try:
        assert wait_state(fs, STREAM_STATE_HEALTHY, 20), "首次连接未在 20s 内 healthy"
        h0 = fs.health()
        base_rev = fs.latest().revision
        print(f"[初始] healthy frames={h0.frames_received} rev={base_rev}")

        # 主动 kill 设备端 minicap，模拟帧流进程崩溃
        subprocess.run([adb_path, "-s", serial, "shell", "pkill", "-f", "minicap"],
                       capture_output=True)
        print("[注入] 已 kill minicap，等待源进入 reconnecting...")
        time.sleep(1.0)
        state_kill = fs.health().state
        print(f"[崩溃后 1s] state={state_kill}")

        # 重连等待期间 capture：应降级 screencap 兜底而不抛（若已恢复则走帧流）
        fallback_before = fs.health().fallback_count
        snap = fs.capture()
        print(f"[重连期间 capture] rev={snap.revision} "
              f"fallback {fallback_before}->{fs.health().fallback_count}")

        # 等待自动重连恢复（backoff + 重启，给 25s 上限）
        recovered = wait_state(fs, STREAM_STATE_HEALTHY, 25)
        h1 = fs.health()
        print(f"[恢复] state={h1.state} frames={h1.frames_received} "
              f"reconnects={h1.reconnects} fallback={h1.fallback_count}")

        # 恢复后 capture 正常
        time.sleep(1.0)
        snap_after = fs.capture()
        h2 = fs.health()
        print(f"[恢复后 capture] rev={snap_after.revision} frames={h2.frames_received}")

        report = {
            "serial": serial,
            "recovered": recovered and h2.state == STREAM_STATE_HEALTHY,
            "reconnects": h2.reconnects,
            "fallback_captures": h2.fallback_count,
            "frames_after": h2.frames_received,
            "frames_grew_after_recovery": h2.frames_received > h0.frames_received,
            "event_counts": dict(sink.counts),
            "recent_events": sink.recent,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))

        assert report["recovered"], "未自动恢复 healthy"
        assert report["reconnects"] >= 1, "未记录重连"
        assert report["frames_grew_after_recovery"], "恢复后帧数未继续增长"
        ev = report["event_counts"]
        assert ev.get("frame-source-event", 0) >= 2, "缺少 reconnecting/connected 事件"
        print("RECOVERY OK")
        return report
    finally:
        fs.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="帧流断连恢复验证（spec 007 M5③）")
    parser.add_argument("--serial", required=True)
    parser.add_argument("--adb-path", default="adb")
    parser.add_argument("--width", type=int, default=720)
    parser.add_argument("--height", type=int, default=1280)
    parser.add_argument("--assets", default="assets/runtime/minicap")
    args = parser.parse_args(argv)
    run(args.serial, args.adb_path, args.width, args.height, args.assets)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
