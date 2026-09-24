"""spec 007 截图通道与弹窗检测 benchmark（真机/模拟器执行）。

用法（在仓库根目录，雷电启动并停在一个静止页面，建议主城）：

    uv run python scripts/benchmark_capture.py --channel screencap --frames 100
    uv run python scripts/benchmark_capture.py --channel screencap --frames 100 --contention
    uv run python scripts/benchmark_capture.py --channel screencap --frames 60 --detect
    uv run python scripts/benchmark_capture.py --channel screencap --frames 60 --detect --json

阶段二（minicap/scrcpy）的 --channel 取值为预留位，当前仅实现 screencap。
检测侧（--detect）统计单轮 detect 耗时、模板匹配次数、OCR 次数、探针拒绝数与帧源复用率。
所有数值仅在真机实测后回填 specs/007-popup-realtime-detection/benchmark-baseline.md，禁止凭空填数。
"""
from __future__ import annotations

import argparse
import json
import queue
import socket
import statistics
import struct
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from shengshu_bot.device import AdbDevice, DeviceError, SynchronizedDevice
from shengshu_bot.frame import OnDemandFrameSource
from shengshu_bot.orchestration.interrupts import PopupRecognizer, load_interrupts
from shengshu_bot.vision import VisionEngine


@dataclass
class Samples:
    values: list[float] = field(default_factory=list)

    def add(self, value: float) -> None:
        self.values.append(value)

    def percentiles(self) -> dict[str, float]:
        if not self.values:
            return {"p50": 0.0, "p95": 0.0, "max": 0.0}
        ordered = sorted(self.values)
        def pct(q: float) -> float:
            index = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
            return ordered[index]
        return {"p50": pct(0.50), "p95": pct(0.95), "max": ordered[-1]}


def _percentiles_ms(samples: Samples) -> dict[str, float]:
    return {key: round(value * 1000, 2) for key, value in samples.percentiles().items()}


def _read_device_settings(config_path: Path) -> dict:
    """轻量读取设备/路径设置，不做 load_config 的完整必填校验（benchmark 用不到游戏包名等）。"""
    settings = {"serial": None, "adb_path": "adb", "width": 720, "height": 1280,
                "interrupts": "assets/interrupts", "ocr_config": None}
    if config_path.is_file():
        data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        device = data.get("device", {})
        paths = data.get("paths", {})
        ocr = data.get("ocr", {})
        settings["serial"] = device.get("serial")
        settings["adb_path"] = str(device.get("adb_path", "adb"))
        settings["width"] = int(device.get("width", 720))
        settings["height"] = int(device.get("height", 1280))
        settings["interrupts"] = paths.get("interrupts", "assets/interrupts")
        settings["ocr_config"] = ocr.get("config_path")
    return settings


def _build_device(args, settings) -> SynchronizedDevice:
    serial = args.serial or settings["serial"]
    if not serial or serial == "CHANGE_ME":
        raise SystemExit("未配置设备 serial：请传 --serial 或在 config/config.yaml 配置 device.serial")
    return SynchronizedDevice(AdbDevice(serial, args.adb_path or settings["adb_path"]))


def benchmark_capture(device, frames) -> dict:
    timings = Samples()
    for _ in range(frames):
        started = time.perf_counter()
        device.screenshot()
        timings.add(time.perf_counter() - started)
    stats = _percentiles_ms(timings)
    p50 = stats["p50"] / 1000
    stats["estimated_fps"] = round(1 / p50, 1) if p50 > 0 else 0.0
    return {"capture_ms": stats, "frames": frames}


def benchmark_monitor(device, frames, period, contention, detect=None) -> dict:
    """模拟监测线程按固定节拍经 FrameSource 取帧；--contention 时工作线程持设备锁制造竞争。"""
    source = OnDemandFrameSource(device)
    fetch = Samples()
    detect_round = Samples()
    counters = {"template_matches": 0, "ocr_runs": 0, "hits": 0}

    recognizer = None
    if detect is not None:
        definitions, vision, ocr_service, mode = detect
        recognizer = PopupRecognizer(vision)
        recognizer.ocr_service = ocr_service
        original_match = vision.match

        def counting_match(screen, spec, **kwargs):
            counters["template_matches"] += 1
            return original_match(screen, spec, **kwargs)

        vision.match = counting_match
        if ocr_service is not None:
            original_recognize = ocr_service.recognize

            def counting_recognize(*a, **kw):
                counters["ocr_runs"] += 1
                return original_recognize(*a, **kw)

            ocr_service.recognize = counting_recognize

    stop = threading.Event()

    def worker():
        # 模拟业务线程：竞争时持设备锁做"密集动作"，否则周期性截图供监测复用
        while not stop.is_set():
            if contention:
                with device._lock:
                    # 模拟业务动作持锁 1~60ms（抖动），期间监测取帧需排队
                    time.sleep(0.001 + (int(time.perf_counter() * 1000) % 60) / 1000)
            else:
                source.capture()
                time.sleep(period)

    def monitor():
        for _ in range(frames):
            started = time.perf_counter()
            snapshot = source.latest(max_age=period)
            fetch.add(time.perf_counter() - started)
            if recognizer is not None:
                definitions, _vision, _ocr, mode = detect
                enabled = tuple(definitions.keys())
                t0 = time.perf_counter()
                found = recognizer.detect(snapshot.screen, definitions, enabled,
                                          mode=mode, frame_revision=snapshot.revision)
                detect_round.add(time.perf_counter() - t0)
                counters["hits"] += len(found)
            remaining = period - (time.perf_counter() - started)
            if remaining > 0:
                time.sleep(remaining)

    worker_thread = threading.Thread(target=worker, daemon=True)
    worker_thread.start()
    monitor()
    stop.set()
    worker_thread.join(timeout=2)

    frame_stats = source.stats()
    result = {
        "period_seconds": period,
        "contention": contention,
        "fetch_ms": _percentiles_ms(fetch),
        "frame_captures": frame_stats.captures,
        "frame_reuses": frame_stats.reuses,
        "reuse_rate": round(frame_stats.reuses / max(1, frame_stats.captures + frame_stats.reuses), 3),
    }
    if recognizer is not None:
        counters["probe_rejects"] = recognizer.probe_rejects
        result["detect_ms"] = _percentiles_ms(detect_round)
        result["detection"] = counters
    return result


def _build_detect_bundle(args, settings):
    interrupts_path = Path(args.interrupts or settings["interrupts"])
    definitions = load_interrupts(interrupts_path)
    if not definitions:
        raise SystemExit(f"未在 {interrupts_path} 加载到弹窗定义")
    vision = VisionEngine((settings["width"], settings["height"]))
    ocr_service = None
    mode = "fast" if args.no_ocr else "full"
    if not args.no_ocr:
        ocr_config = settings["ocr_config"]
        try:
            from shengshu_bot.ocr import RapidOcrService
            ocr_service = RapidOcrService(Path(ocr_config)) if ocr_config else RapidOcrService(None)
        except Exception as exc:  # OCR 依赖缺失时降级 fast 并提示
            print(f"[warn] OCR 服务不可用，检测侧降级为 fast（不跑 OCR 弹窗）: {exc}")
            mode = "fast"
    return definitions, vision, ocr_service, mode


class MinicapStream:
    """minicap socket 帧流（仅用于 benchmark；生产实现见 StreamFrameSource）。"""

    def __init__(self, adb_path: str, serial: str, width: int, height: int,
                 port: int = 17170):
        self.adb = adb_path
        self.serial = serial
        self.width = width
        self.height = height
        self.port = port
        self._server = None
        self._sock = None
        self._q: queue.Queue = queue.Queue(maxsize=4000)
        self._running = False
        self._reader_error: list[Exception] = []

    def _adb(self, *params) -> list[str]:
        return [self.adb, "-s", self.serial, *params]

    def deploy(self, assets_dir: Path) -> None:
        """push minicap 与 minicap.so（幂等）。assets_dir 指向 x86_64 目录。"""
        for name, remote in (("minicap", "/data/local/tmp/minicap"),
                             ("minicap.so", "/data/local/tmp/minicap.so")):
            src = assets_dir / name
            if not src.is_file():
                raise SystemExit(f"缺少 minicap 二进制: {src}")
            subprocess.run(self._adb("push", str(src), remote), check=True,
                           capture_output=True)
        subprocess.run(self._adb("shell", "chmod", "777",
                                 "/data/local/tmp/minicap",
                                 "/data/local/tmp/minicap.so"),
                       capture_output=True)

    def start(self) -> dict:
        subprocess.run(self._adb("shell", "pkill", "-f", "minicap"),
                       capture_output=True)
        projection = f"{self.width}x{self.height}@{self.width}x{self.height}/0"
        self._server = subprocess.Popen(
            self._adb("shell",
                      f"LD_LIBRARY_PATH=/data/local/tmp /data/local/tmp/minicap "
                      f"-P {projection}"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(2.0)
        subprocess.run(self._adb("forward", f"tcp:{self.port}",
                                 "localabstract:minicap"), check=True,
                       capture_output=True)
        self._sock = socket.create_connection(("127.0.0.1", self.port),
                                              timeout=10)
        self._sock.settimeout(10)
        banner = self._recvn(24)
        (version, hsize, pid, rw, rh, vw, vh, orient,
         quirks) = struct.unpack("<2B I 4I 2B", banner)
        self._running = True
        threading.Thread(target=self._reader, daemon=True).start()
        return {"version": version, "header_size": hsize, "pid": pid,
                "real": f"{rw}x{rh}", "virt": f"{vw}x{vh}",
                "orientation": orient, "quirks": quirks}

    def _recvn(self, n: int) -> bytes:
        chunks = []
        remaining = n
        while remaining > 0:
            chunk = self._sock.recv(remaining)
            if not chunk:
                raise ConnectionError("minicap 连接中断")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _reader(self) -> None:
        buf = bytearray()
        try:
            while self._running:
                chunk = self._sock.recv(65536)
                if not chunk:
                    raise ConnectionError("minicap 帧中断")
                buf += chunk
                while True:
                    soi = buf.find(b"\xff\xd8")
                    if soi == -1:
                        break
                    eoi = buf.find(b"\xff\xd9", soi + 2)
                    if eoi == -1:
                        if soi > 0:
                            del buf[:soi]
                        break
                    jpeg = bytes(buf[soi: eoi + 2])
                    del buf[: eoi + 2]
                    self._q.put((jpeg, time.perf_counter()), timeout=10)
        except Exception as exc:  # noqa: BLE001
            if self._running:
                self._reader_error.append(exc)

    def collect(self, frames: int) -> list[tuple[bytes, float]]:
        out: list[tuple[bytes, float]] = []
        while len(out) < frames:
            try:
                out.append(self._q.get(timeout=10))
            except queue.Empty:
                break
        return out

    def close(self) -> None:
        self._running = False
        if self._sock:
            self._sock.close()
        if self._server:
            self._server.terminate()
            try:
                self._server.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._server.kill()
        subprocess.run(self._adb("shell", "pkill", "-f", "minicap"),
                       capture_output=True)
        subprocess.run(self._adb("forward", "--remove", f"tcp:{self.port}"),
                       capture_output=True)


def benchmark_minicap(args, settings) -> dict:
    import cv2
    import numpy as np

    serial = args.serial or settings["serial"]
    if not serial or serial == "CHANGE_ME":
        raise SystemExit("未配置设备 serial：请传 --serial")
    adb_path = args.adb_path or settings["adb_path"]
    stream = MinicapStream(adb_path, serial, settings["width"],
                           settings["height"], port=args.port)
    assets_dir = Path("assets/runtime/minicap/x86_64")
    try:
        stream.deploy(assets_dir)
        banner = stream.start()
        t0 = time.perf_counter()
        collected = stream.collect(args.frames)
        wall = time.perf_counter() - t0

        intervals = [collected[i][1] - collected[i - 1][1]
                     for i in range(1, len(collected))]
        sizes = [len(item[0]) for item in collected]
        gaps = [gap for gap in intervals if gap > 1.0]
        decode_ok = decode_fail = 0
        for jpeg, _ts in collected:
            img = cv2.imdecode(np.frombuffer(jpeg, np.uint8),
                               cv2.IMREAD_COLOR)
            if img is not None and img.size > 0:
                decode_ok += 1
            else:
                decode_fail += 1

        interval_samples = Samples()
        for gap in intervals:
            interval_samples.add(gap)
        result = {
            "banner": banner,
            "frames": len(collected),
            "wall_seconds": round(wall, 2),
            "fps": round(len(collected) / max(wall, 1e-6), 1),
            "frame_interval_ms": _percentiles_ms(interval_samples),
            "jpeg_kb": {"p50": round(statistics.median(sizes) / 1024, 1),
                        "max": round(max(sizes) / 1024, 1)} if sizes else {},
            "decode_ok": decode_ok,
            "decode_fail": decode_fail,
            "gaps_over_1s": len(gaps),
            "reader_error": repr(stream._reader_error[0])
            if stream._reader_error else None,
        }
        return result
    finally:
        stream.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="截图通道与弹窗检测 benchmark（spec 007）")
    parser.add_argument("--channel", default="screencap", choices=["screencap", "minicap", "scrcpy"])
    parser.add_argument("--frames", type=int, default=100)
    parser.add_argument("--period", type=float, default=0.5, help="监测取帧周期秒")
    parser.add_argument("--contention", action="store_true", help="模拟工作线程持锁的密集动作")
    parser.add_argument("--detect", action="store_true", help="额外统计弹窗检测侧耗时/调用数")
    parser.add_argument("--no-ocr", action="store_true", help="检测侧只用 fast 通道（不初始化 OCR）")
    parser.add_argument("--config", default="config/config.yaml")
    parser.add_argument("--interrupts", default=None)
    parser.add_argument("--serial", default=None)
    parser.add_argument("--adb-path", default=None)
    parser.add_argument("--port", type=int, default=17170,
                        help="minicap localabstract 转发的本地端口")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = parser.parse_args(argv)

    settings = _read_device_settings(Path(args.config))

    if args.channel == "minicap":
        report = {"channel": "minicap",
                  "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                  "stream": benchmark_minicap(args, settings)}
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            s = report["stream"]
            iv = s["frame_interval_ms"]
            print(f"[minicap] {s['frames']} 帧 / {s['wall_seconds']}s  "
                  f"{s['fps']} fps  banner={s['banner']}")
            print(f"[帧间隔] p50={iv['p50']}ms p95={iv['p95']}ms "
                  f"max={iv['max']}ms  JPEG={s['jpeg_kb']}")
            print(f"[解码] ok={s['decode_ok']} fail={s['decode_fail']}  "
                  f"断流(>1s)={s['gaps_over_1s']}  reader_error={s['reader_error']}")
        return 0

    if args.channel != "screencap":
        raise SystemExit(f"--channel {args.channel} 为预留，当前实现 screencap/minicap")

    try:
        device = _build_device(args, settings)
        if not device.is_online():
            raise DeviceError("设备不在线，请启动雷电/连接 ADB（可先跑 shengshu-bot doctor）")
    except DeviceError as exc:
        raise SystemExit(f"连接设备失败: {exc}") from exc

    report = {"channel": args.channel, "captured_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    report["capture"] = benchmark_capture(device, args.frames)

    detect_bundle = _build_detect_bundle(args, settings) if args.detect else None
    report["monitor"] = benchmark_monitor(device, args.frames, args.period, args.contention, detect_bundle)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        cap = report["capture"]["capture_ms"]
        mon = report["monitor"]
        print(f"[截图] {args.frames} 帧  p50={cap['p50']}ms p95={cap['p95']}ms max={cap['max']}ms  估算 {cap['estimated_fps']} fps")
        print(f"[取帧] contention={mon['contention']}  fetch p50={mon['fetch_ms']['p50']}ms "
              f"p95={mon['fetch_ms']['p95']}ms max={mon['fetch_ms']['max']}ms  "
              f"captures={mon['frame_captures']} reuses={mon['frame_reuses']} 复用率={mon['reuse_rate']}")
        if "detect_ms" in mon:
            d = mon["detect_ms"]; c = mon["detection"]
            print(f"[检测] 单轮 p50={d['p50']}ms p95={d['p95']}ms max={d['max']}ms  "
                  f"模板={c['template_matches']} OCR={c['ocr_runs']} 探针拒绝={c['probe_rejects']} 命中={c['hits']}")
        print("提示：静止/动态两组分别实测，数据回填 benchmark-baseline.md（未测不得填数）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
