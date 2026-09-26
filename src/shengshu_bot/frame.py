"""共享帧源（spec 007 阶段一）。

工作线程与弹窗监测线程通过同一 FrameSource 获取"最新画面"，避免两条路径各自
截图、争抢设备锁。阶段二的常驻帧流（minicap/scrcpy）只需实现同一协议。

- latest(max_age)：帧龄不超过 max_age 时直接复用缓存帧（零设备调用），否则刷新。
- capture()：强制截取新帧，revision 单调递增。
- 截图耗时用真实 perf_counter 计量；帧龄/节拍用可注入的 clock（测试可控）。
"""
from __future__ import annotations

import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

import cv2
import numpy as np

from .device import AndroidDevice, DeviceError
from .geometry import NormalizedRegion

# 耗时分布保留的最近样本上限
_LATENCY_SAMPLES = 200

# ---- 静止帧差（spec 007 US3 / data-model §4）----
# 画面切成 12×20 网格（720×1280 下每格 60×64）
FRAME_DIFF_GRID_COLS = 12
FRAME_DIFF_GRID_ROWS = 20
# 单像素灰度差超过该值计为"变化像素"
FRAME_DIFF_CELL_GRAY_DELTA = 25
# 单格内变化像素占比超过该值，判该格发生变化
FRAME_DIFF_CELL_CHANGED_RATIO = 0.02
# 全局变化格占比低于该值，判整帧静止（is_idle=True，跳过整轮检测）
FRAME_DIFF_GLOBAL_IDLE_RATIO = 0.03

# BGR → 灰度（Rec. 601 luma）
_LUMA_WEIGHTS = np.array([0.114, 0.587, 0.299], dtype=np.float32)


@dataclass(frozen=True)
class FrameSnapshot:
    """某一时刻的画面快照。同一 revision 的 screen 内容必须相同，调用方不得写图像。"""
    screen: np.ndarray
    revision: int
    captured_at: float


@dataclass
class FrameSourceStats:
    captures: int = 0
    reuses: int = 0
    capture_ms_p50: float = 0.0
    capture_ms_p95: float = 0.0
    last_frame_age_ms: float = 0.0


class FrameSource(Protocol):
    """统一的最新画面入口（阶段二 StreamFrameSource 实现同一协议）。"""

    def latest(self, max_age: float | None = None) -> FrameSnapshot: ...

    def capture(self) -> FrameSnapshot: ...

    def capture_lossless(self) -> FrameSnapshot: ...

    def stats(self) -> FrameSourceStats: ...


def _percentile(sorted_values: list[float], q: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    position = q * (len(sorted_values) - 1)
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    fraction = position - low
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * fraction


class OnDemandFrameSource:
    """按需截图 + 最近帧缓存的帧源（阶段一实现）。"""

    def __init__(self, device: AndroidDevice, clock: Callable[[], float] = time.monotonic):
        self._device = device
        self._clock = clock
        self._lock = threading.RLock()
        self._latest: FrameSnapshot | None = None
        self._revision = 0
        self._captures = 0
        self._reuses = 0
        self._latencies: list[float] = []

    def capture(self) -> FrameSnapshot:
        # 真实墙钟计量截图耗时，不受注入 clock 影响
        started = time.perf_counter()
        screen = self._device.screenshot()  # 失败时直接上抛，不产生半更新快照
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        with self._lock:
            self._revision += 1
            snapshot = FrameSnapshot(screen=screen, revision=self._revision,
                                     captured_at=self._clock())
            self._latest = snapshot
            self._captures += 1
            self._latencies.append(elapsed_ms)
            if len(self._latencies) > _LATENCY_SAMPLES:
                self._latencies = self._latencies[-_LATENCY_SAMPLES:]
            return snapshot

    def latest(self, max_age: float | None = None) -> FrameSnapshot:
        with self._lock:
            if self._latest is not None and (
                max_age is None or self._clock() - self._latest.captured_at <= max_age
            ):
                self._reuses += 1
                return self._latest
        return self.capture()

    def capture_lossless(self) -> FrameSnapshot:
        # 按需帧源本就是无损 PNG，无损取帧等同强制新截
        return self.capture()

    def stats(self) -> FrameSourceStats:
        with self._lock:
            ordered = sorted(self._latencies)
            age_ms = (self._clock() - self._latest.captured_at) * 1000.0 if self._latest else 0.0
            return FrameSourceStats(
                captures=self._captures,
                reuses=self._reuses,
                capture_ms_p50=_percentile(ordered, 0.50),
                capture_ms_p95=_percentile(ordered, 0.95),
                last_frame_age_ms=age_ms,
            )


# ---- 阶段二：常驻帧流（spec 007 US5 / research D12）----

STREAM_STATE_STOPPED = "stopped"
STREAM_STATE_STARTING = "starting"
STREAM_STATE_HEALTHY = "healthy"
STREAM_STATE_RECONNECTING = "reconnecting"

_SOCKET_IDLE_TIMEOUT = 2.0
# 帧龄看门狗：正常帧间隔 p95≈32ms、max≈125ms。健康连接超过 3s 无新帧即判定
# 帧流静默卡死（TCP 未断但 minicap/forward 停推），主动 tear down 重连。
_STALE_FRAME_SECONDS = 3.0
# 连接建立后第一帧的宽限（部署/首帧比稳态慢），超过仍无帧也重连。
_FIRST_FRAME_GRACE_SECONDS = 15.0
_CLEANUP_ADB_TIMEOUT = 8.0
# minicap 进程启动到监听 localabstract 的就绪窗口（单次连接轮询、就绪即提前）。
_SERVER_READY_TIMEOUT = 2.0
# 连接/banner 阶段失败（server 进程仍存活）时，保留 server、只重连 socket 的快速重试次数。
_CONNECT_FAST_RETRIES = 5
# socket 快速重试起始间隔（秒），逐次轻微增长。
_FAST_RECONNECT_BASE = 0.3
# server 级重启 backoff 封顶（原 30s 偏长，坏状态自愈过慢）。
_MAX_RECONNECT_BACKOFF = 10.0
# 不允许降级时，等待帧流从冷启动/重连恢复的总预算：冷启动约 2-3s、若干快速
# 重连；超过该预算仍无帧才判定高效方案确实不可用。
_UNAVAILABLE_DEFAULT_TIMEOUT = 20.0


@dataclass
class StreamHealth:
    state: str = STREAM_STATE_STOPPED
    connected_at: float = 0.0
    last_frame_at: float = 0.0
    reconnects: int = 0
    frames_received: int = 0
    bad_frames: int = 0
    fallback_count: int = 0
    last_error: str | None = None


def _pick_free_port() -> int:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]
    finally:
        probe.close()


class StreamFrameSource:
    """minicap 常驻帧流帧源（阶段二）。

    后台线程启动并维护 minicap：push 二进制 → socket 服务 → adb forward → 连接 →
    持续解码 JPEG 更新内存最新帧。latest()/capture() 读内存，零设备锁竞争；
    帧流断开自动重连，等待/重连期间 capture() 降级 screencap（fallback）兜底。

    帧流走独立 adb 连接，不经过 SynchronizedDevice，与控制通道（tap/swipe）分离。
    on_event 回调上报卡顿/重连/降级（M4 接入事件汇）。
    """

    def __init__(
        self,
        adb_path: str,
        serial: str,
        width: int,
        height: int,
        *,
        assets_dir: Path | str = Path("assets/runtime/minicap"),
        abi: str = "x86_64",
        port: int | None = None,
        clock: Callable[[], float] = time.monotonic,
        fallback=None,
        auto_deploy: bool = True,
        wait_timeout: float = 0.5,
        connect_timeout: float = 15.0,
        unavailable_timeout: float = _UNAVAILABLE_DEFAULT_TIMEOUT,
        socket_name: str = "minicap",
        jpeg_quality: int = 100,
        lossless=None,
        on_event: Callable[[str, dict], None] | None = None,
    ):
        self.adb_path = adb_path
        self.serial = serial
        self.width = width
        self.height = height
        self.assets_dir = Path(assets_dir) / abi
        self.port = port
        self._clock = clock
        self._fallback = fallback
        self.auto_deploy = auto_deploy
        self.wait_timeout = wait_timeout
        self.connect_timeout = connect_timeout
        self.unavailable_timeout = unavailable_timeout
        self.socket_name = socket_name
        self.jpeg_quality = int(jpeg_quality)
        self._lossless = lossless
        self._on_event = on_event

        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._latest: FrameSnapshot | None = None
        self._revision = 0
        self.captures = 0
        self.reuses = 0
        self._latencies: list[float] = []
        # 长稳统计：相邻好帧间隔（秒）。重连不重置 _last_good_frame_at，
        # 使重连后第一帧间隔包含整个断线时长（真实反映画面多久未更新）。
        self._frame_intervals: list[float] = []
        self._last_good_frame_at: float = 0.0
        self._health = StreamHealth()
        self._deployed = False
        self._server: subprocess.Popen | None = None
        self._sock: socket.socket | None = None
        self._bound_port: int | None = port
        self._forward_established = False
        self._connect_fail_streak = 0

    # ---- 生命周期 ----
    def start(self) -> "StreamFrameSource":
        if self._thread is not None:
            return self
        self._stop.clear()
        if self._bound_port is None:
            self._bound_port = _pick_free_port()
        self._set_state(STREAM_STATE_STARTING)
        self._thread = threading.Thread(
            target=self._run, name=f"stream-frame-{self.serial}", daemon=True)
        self._thread.start()
        return self

    def close(self, timeout: float = 5.0) -> None:
        self._stop.set()
        # shutdown 让正阻塞在 recv 的接收线程立即抛错退出（否则要等 recv 超时）
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=timeout)
        try:
            self._cleanup_connection()
        finally:
            self._set_state(STREAM_STATE_STOPPED)

    def __enter__(self) -> "StreamFrameSource":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()

    # ---- FrameSource 协议 ----
    def latest(self, max_age: float | None = None) -> FrameSnapshot:
        with self._cond:
            if self._latest is not None and (
                max_age is None
                or self._clock() - self._latest.captured_at <= max_age
            ):
                self.reuses += 1
                return self._latest
        return self.capture()

    def capture(self) -> FrameSnapshot:
        started = time.perf_counter()
        # 允许降级：仅等一个快速窗口(wait_timeout)，无帧即 screencap 兜底（行为不变）。
        # 不允许降级：在不可用总预算(unavailable_timeout)内等待帧流冷启动/重连恢复，
        # 新帧到达立即返回；只有持续超过预算仍无帧（高效方案确实不可用）才抛错。
        budget = (self.wait_timeout if self._fallback is not None
                  else self.unavailable_timeout)
        active_states = (STREAM_STATE_HEALTHY, STREAM_STATE_STARTING,
                         STREAM_STATE_RECONNECTING)
        with self._cond:
            base = self._revision
            while self._revision == base:
                if self._health.state not in active_states:
                    break  # stopped：帧流未运行
                remaining = started + budget - time.perf_counter()
                if remaining <= 0:
                    break
                self._cond.wait_for(
                    lambda: self._revision > base
                    or self._health.state not in active_states,
                    min(self.wait_timeout, max(0.001, remaining)))
            if self._revision > base:
                self.captures += 1
                self._latencies.append(
                    (time.perf_counter() - started) * 1000.0)
                return self._latest
        return self._fallback_capture()

    def capture_lossless(self) -> FrameSnapshot:
        """显式无损取帧：绕过 minicap JPEG（恒 4:2:0），走 screencap 无损帧源。

        供启用窄容差 color_filter 的 OCR 使用；这是业务主动要求的精确帧，不计入
        fallback_count / frame-fallback（语义与"自动降级"不同）。
        """
        if self._lossless is None:
            raise DeviceError("帧源未配置无损通道")
        return self._lossless.capture()

    def stats(self) -> FrameSourceStats:
        with self._cond:
            ordered = sorted(self._latencies)
            age = ((self._clock() - self._latest.captured_at) * 1000.0
                   if self._latest else 0.0)
            return FrameSourceStats(
                captures=self.captures,
                reuses=self.reuses,
                capture_ms_p50=_percentile(ordered, 0.50),
                capture_ms_p95=_percentile(ordered, 0.95),
                last_frame_age_ms=age,
            )

    def health(self) -> StreamHealth:
        with self._cond:
            return StreamHealth(**self._health.__dict__)

    def frame_timing(self) -> dict:
        """长稳帧间隔汇总：分位数（ms）、>1s 卡顿次数与累计时长（秒）。

        - 间隔含重连后第一帧（其间隔覆盖整个断线期）；
        - 另计入"在途无帧期"（now - 最后好帧），使帧流静默卡死（还没收到下一帧）也可见。
        """
        with self._cond:
            intervals = list(self._frame_intervals)
            now = self._clock()
            current_age = (now - self._last_good_frame_at
                           if self._last_good_frame_at > 0.0 else 0.0)
        gaps = [iv for iv in intervals if iv > 1.0]
        max_interval = max(intervals) if intervals else 0.0
        if current_age > 1.0:
            gaps = gaps + [current_age]
            max_interval = max(max_interval, current_age)
        ordered = sorted(intervals)
        return {
            "samples": len(intervals),
            "p50_ms": round(_percentile(ordered, 0.50) * 1000, 2),
            "p95_ms": round(_percentile(ordered, 0.95) * 1000, 2),
            "max_ms": round(max_interval * 1000, 2),
            "gaps_over_1s": len(gaps),
            "gap_seconds": round(sum(gaps), 3),
            "current_age_s": round(current_age, 2),
        }

    # ---- 内部：降级 ----
    def _fallback_capture(self) -> FrameSnapshot:
        with self._cond:
            self._health.fallback_count += 1
        if self._fallback is None:
            raise DeviceError("帧流不可用且未配置 screencap 兜底")
        snap = self._fallback.capture()
        with self._cond:
            self._revision += 1
            wrapped = FrameSnapshot(snap.screen, self._revision, self._clock())
            self._latest = wrapped
            self.captures += 1
            self._emit_locked("frame-fallback",
                              {"reason": "stream_unavailable"})
            return wrapped

    # ---- 内部：接收线程 / 重连状态机 ----
    def _run(self) -> None:
        server_restarts = 0
        while not self._stop.is_set():
            try:
                self._open_connection()
            except Exception as exc:  # noqa: BLE001
                if self._stop.is_set():
                    break
                # 快速 socket 重试也失败：重启 minicap server（forward 保留复用）
                self._restart_server(exc, server_restarts)
                server_restarts += 1
                continue
            server_restarts = 0
            with self._cond:
                self._health.state = STREAM_STATE_HEALTHY
                self._health.connected_at = self._clock()
                self._health.last_error = None
                self._cond.notify_all()
                self._emit_locked("stream-connected", {})
            receive_error = None
            try:
                self._receive_loop(self._sock)
            except Exception as exc:  # noqa: BLE001
                receive_error = exc
            if self._stop.is_set():
                break
            # receive 阶段失败（连接关闭/帧流静默）：关闭坏 socket、重启 server。
            # 帧流静默（TCP 未断但不推帧）无法靠重连恢复，必须重启 minicap。
            self._close_socket()
            self._restart_server(
                receive_error or ConnectionError("minicap 连接结束"),
                server_restarts)
            server_restarts += 1

    def _open_connection(self) -> None:
        """确保 minicap server 运行，并建立一条读满 banner 的连接。

        server 进程与 forward 在本帧源生命周期内只创建一次并复用；连接或 banner
        失败时只重连 socket（快速、有上限），不杀 server、不动 forward。
        """
        if self.auto_deploy and not self._deployed:
            self._deploy()
        self._ensure_server()
        self._ensure_forward()
        last_exc: Exception | None = None
        for fast_attempt in range(_CONNECT_FAST_RETRIES + 1):
            if self._stop.is_set():
                raise DeviceError("帧流启动被中止")
            self._close_socket()
            sock = None
            try:
                sock = socket.create_connection(
                    ("127.0.0.1", self._bound_port), timeout=1.0)
                sock.settimeout(_SOCKET_IDLE_TIMEOUT)
                banner = self._recvn(sock, 24)
                (_v, _h, _pid, rw, rh, vw, vh, _o,
                 _q) = struct.unpack("<2B I 4I 2B", banner)
                if (rw, rh) != (self.width, self.height):
                    raise DeviceError(
                        f"minicap 分辨率 {rw}x{rh} 与配置 {self.width}x{self.height} 不符")
                self._sock = sock
                return
            except (OSError, ConnectionError, DeviceError) as exc:
                last_exc = exc
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass
                self._ensure_server()  # server 若已退出则补启动，否则保留
                if fast_attempt < _CONNECT_FAST_RETRIES:
                    with self._cond:
                        self._health.reconnects += 1
                        self._health.state = STREAM_STATE_STARTING
                        self._health.last_error = str(exc)[:200]
                        self._cond.notify_all()
                    self._stop.wait(_FAST_RECONNECT_BASE + 0.15 * fast_attempt)
        raise DeviceError(
            f"minicap 连续 {_CONNECT_FAST_RETRIES + 1} 次连接无 banner: {last_exc}") from last_exc

    def _ensure_server(self) -> None:
        """minicap server 进程不在则启动；活进程不重复启动、不 pkill。"""
        if self._server is not None and self._server.poll() is None:
            return
        if self._server is not None:
            try:
                self._server.kill()
            except OSError:
                pass
            self._server = None
        self._adb("shell", "pkill", "-f", "minicap", check=False)
        projection = (f"{self.width}x{self.height}@"
                      f"{self.width}x{self.height}/0")
        quality = max(1, min(100, int(self.jpeg_quality)))
        self._server = subprocess.Popen(
            [self.adb_path, "-s", self.serial, "shell",
             f"LD_LIBRARY_PATH=/data/local/tmp /data/local/tmp/minicap "
             f"-P {projection} -Q {quality}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _ensure_forward(self) -> None:
        if self._forward_established:
            return
        self._adb("forward", f"tcp:{self._bound_port}",
                  f"localabstract:{self.socket_name}")
        self._forward_established = True

    def _close_socket(self) -> None:
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
            self._sock = None

    def _restart_server(self, exc, restart_count: int) -> None:
        """server 级重启：杀进程、pkill，forward 保留复用；指数 backoff（有封顶）。"""
        with self._cond:
            self._health.reconnects += 1
            self._health.state = STREAM_STATE_RECONNECTING
            self._health.last_error = str(exc)[:200]
            self._health.last_frame_at = 0.0
            self._cond.notify_all()
            self._emit_locked("stream-reconnecting",
                              {"error": str(exc)[:200],
                               "server_restart": restart_count + 1})
        self._cleanup_server()
        backoff = min(_MAX_RECONNECT_BACKOFF,
                      float(2 ** min(restart_count + 1, 4)))
        self._stop.wait(backoff)

    def _receive_loop(self, sock: socket.socket) -> None:
        buf = bytearray()
        loop_started = self._clock()
        while not self._stop.is_set():
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                now = self._clock()
                with self._cond:
                    last = self._health.last_frame_at
                if last > 0.0:
                    idle, grace = now - last, _STALE_FRAME_SECONDS
                else:
                    idle, grace = now - loop_started, _FIRST_FRAME_GRACE_SECONDS
                if idle > grace:
                    raise ConnectionError(
                        f"minicap 帧流静默无帧 {idle:.1f}s")
                continue
            if not chunk:
                raise ConnectionError("minicap 连接关闭")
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
                if len(jpeg) <= 4:
                    with self._cond:
                        self._health.bad_frames += 1
                    continue
                try:
                    img = cv2.imdecode(np.frombuffer(jpeg, np.uint8),
                                       cv2.IMREAD_COLOR)
                except cv2.error:
                    with self._cond:
                        self._health.bad_frames += 1
                    continue
                if img is None or img.size == 0:
                    with self._cond:
                        self._health.bad_frames += 1
                    continue
                with self._cond:
                    now = self._clock()
                    self._revision += 1
                    self._latest = FrameSnapshot(img, self._revision, now)
                    self._health.frames_received += 1
                    self._health.last_frame_at = now
                    if self._last_good_frame_at > 0.0:
                        self._frame_intervals.append(
                            now - self._last_good_frame_at)
                    self._last_good_frame_at = now
                    self._cond.notify_all()

    def _deploy(self) -> None:
        for name, remote in (("minicap", "/data/local/tmp/minicap"),
                             ("minicap.so", "/data/local/tmp/minicap.so")):
            src = self.assets_dir / name
            if not src.is_file():
                raise DeviceError(f"缺少 minicap 二进制: {src}")
            self._adb("push", str(src), remote)
        self._adb("shell", "chmod", "777", "/data/local/tmp/minicap",
                  "/data/local/tmp/minicap.so")
        self._deployed = True

    # ---- 内部：ADB / 清理 / 状态 ----
    def _adb(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                [self.adb_path, "-s", self.serial, *args],
                check=check, capture_output=True, text=True,
                timeout=self.connect_timeout)
        except (OSError, subprocess.SubprocessError) as exc:
            raise DeviceError(
                f"minicap adb 调用失败 {' '.join(args)}: {exc}") from exc

    @staticmethod
    def _recvn(sock: socket.socket, n: int) -> bytes:
        chunks = []
        remaining = n
        while remaining > 0:
            chunk = sock.recv(remaining)
            if not chunk:
                raise ConnectionError("minicap 连接中断")
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)

    def _cleanup_server(self) -> None:
        """杀 minicap server 进程并 pkill（不动 forward，供重连复用）。"""
        if self._server is not None:
            try:
                self._server.terminate()
                self._server.wait(timeout=3)
            except Exception:  # noqa: BLE001
                try:
                    self._server.kill()
                except OSError:
                    pass
            self._server = None
        self._safe_adb("shell", "pkill", "-f", "minicap")

    def _cleanup_connection(self) -> None:
        """全量清理（close 用）：socket、server、forward，每步独立吞异常。"""
        self._close_socket()
        self._cleanup_server()
        if self._forward_established and self._bound_port is not None:
            self._safe_adb("forward", "--remove", f"tcp:{self._bound_port}")
            self._forward_established = False

    def _safe_adb(self, *args: str) -> None:
        """清理专用 adb：短超时、吞掉一切异常（含 adb server 假死）。"""
        try:
            subprocess.run(
                [self.adb_path, "-s", self.serial, *args],
                capture_output=True, timeout=_CLEANUP_ADB_TIMEOUT)
        except Exception:  # noqa: BLE001
            pass

    def _set_state(self, state: str) -> None:
        with self._cond:
            self._health.state = state
            self._cond.notify_all()

    def _emit_locked(self, event: str, payload: dict) -> None:
        if self._on_event is not None:
            data = {"serial": self.serial, **payload}
            try:
                self._on_event(event, data)
            except Exception:  # noqa: BLE001
                pass


def build_frame_source(device, *, frame_mode: str = "on-demand",
                       adb_path: str = "adb", serial: str | None = None,
                       width: int = 720, height: int = 1280,
                       assets_dir: Path | str = Path("assets/runtime/minicap"),
                       event_sink=None,
                       allow_fallback: bool = False,
                       unavailable_timeout: float = _UNAVAILABLE_DEFAULT_TIMEOUT,
                       jpeg_quality: int = 100,
                       clock: Callable[[], float] = time.monotonic):
    """帧源单一构造点（spec 007 T035）：按 frame_mode 返回 OnDemand 或 Stream。

    - on-demand：ADB screencap 按需截图（阶段一，默认）。
    - stream：minicap 常驻帧流。allow_fallback=True 时以 OnDemand(screencap) 作为断流
      降级兜底；allow_fallback=False（默认）时不配置兜底，帧流不可用即抛 DeviceError，
      避免在未察觉的降级模式下跑出与高效模式不同的结果。
      帧流连接/重连/降级事件经 event_sink 上报（写入 message，可进日志）。
    装配层只应通过本函数构造帧源，业务/检测/门禁对两种实现零感知。
    """
    mode = (frame_mode or "on-demand").lower()
    if mode in ("ondemand", "on-demand", "screencap"):
        return OnDemandFrameSource(device, clock=clock)
    if mode in ("stream", "minicap"):
        on_demand = OnDemandFrameSource(device, clock=clock)
        fallback = on_demand if allow_fallback else None
        on_event = None
        if event_sink is not None:
            def on_event(event: str, payload: dict) -> None:
                detail = ", ".join(f"{k}={v}" for k, v in payload.items())
                event_sink.publish(
                    "frame-source-event", stage="frame-source",
                    message=f"帧源 {event} {detail}".strip()[:200])
        return StreamFrameSource(
            adb_path, serial, width, height, assets_dir=assets_dir,
            clock=clock, fallback=fallback, lossless=on_demand,
            on_event=on_event,
            unavailable_timeout=unavailable_timeout,
            jpeg_quality=jpeg_quality).start()
    raise ValueError(f"未知帧源模式: {frame_mode}")


# ---- 设备级共享帧源单例（工作台全程复用，spec008 治本）----
_SHARED_FRAME_SOURCE_ATTR = "_shengshu_shared_frame_source"
_SHARED_FRAME_EVENT_TARGET_ATTR = "_shengshu_shared_frame_event_target"


class _DeviceFrameEventSink:
    """把共享帧源事件转发给设备上当前注册的事件 sink（manager 就绪后绑定）。"""

    def __init__(self, device):
        self._device = device

    def publish(self, event_type, **payload):
        target = getattr(self._device, _SHARED_FRAME_EVENT_TARGET_ATTR, None)
        if target is not None:
            target.publish(event_type, **payload)


def get_shared_frame_source(device, *, config,
                            clock: Callable[[], float] = time.monotonic):
    """设备级共享帧源单例：跨 run / 跨账号复用同一帧源。

    minicap 进程与 forward 只创建一次，避免每个 run 结束都 kill/重启 minicap 而高频
    触发"连接中断 / 无 banner"故障。context 工厂应调用本函数，把同一帧源注入每个 context。
    帧源事件经设备级转发 sink 上报，manager 的事件通道就绪后由 bind_device_events 绑定。
    """
    frame_source = getattr(device, _SHARED_FRAME_SOURCE_ATTR, None)
    if frame_source is None:
        frame_source = build_frame_source(
            device,
            frame_mode=config.frame_source,
            adb_path=config.adb_path,
            serial=config.serial,
            width=config.width,
            height=config.height,
            assets_dir=config.stream_assets_path,
            event_sink=_DeviceFrameEventSink(device),
            allow_fallback=config.allow_runtime_fallback,
            jpeg_quality=config.minicap_jpeg_quality,
            clock=clock)
        try:
            setattr(device, _SHARED_FRAME_SOURCE_ATTR, frame_source)
        except Exception:  # noqa: BLE001
            pass
    return frame_source


def close_shared_frame_source(device) -> None:
    """关闭并清除设备级共享帧源（工作台关闭 / 设备切换时调用）。"""
    frame_source = getattr(device, _SHARED_FRAME_SOURCE_ATTR, None)
    if frame_source is not None:
        try:
            frame_source.close()
        except Exception:  # noqa: BLE001
            pass
    try:
        setattr(device, _SHARED_FRAME_SOURCE_ATTR, None)
    except Exception:  # noqa: BLE001
        pass


@dataclass(eq=False)
class FrameDiff:
    """两帧之间的网格级变化结果。changed_cells shape=(rows, cols)，首帧全 True。"""
    changed_cells: np.ndarray
    changed_ratio: float
    is_idle: bool
    cols: int
    rows: int
    cell_w: int
    cell_h: int
    width: int
    height: int

    def region_changed(self, region: NormalizedRegion) -> bool:
        """归一化区域覆盖到的格子里是否存在变化；全屏区域在任意变化时都为 True。"""
        x1, y1, x2, y2 = region.pixels(self.width, self.height)
        c0 = max(0, x1 // self.cell_w)
        c1 = min(self.cols, int(np.ceil(x2 / self.cell_w)))
        r0 = max(0, y1 // self.cell_h)
        r1 = min(self.rows, int(np.ceil(y2 / self.cell_h)))
        if c1 <= c0 or r1 <= r0:
            return False
        return bool(self.changed_cells[r0:r1, c0:c1].any())


class FrameDiffer:
    """降采样灰度网格帧差。只持有"上一帧网格"，由唯一的后台监测线程驱动（data-model §11）。

    判定分两级：
    - 单格：格内前后帧灰度差 >cell_gray_delta 的像素占比 >cell_changed_ratio → 该格变化；
    - 全局：变化格占比 <global_idle_ratio → is_idle（整轮弹窗检测可跳过）。
    首帧（或画面尺寸变化）一律非静止，避免启动漏检。
    """

    def __init__(
        self,
        cols: int = FRAME_DIFF_GRID_COLS,
        rows: int = FRAME_DIFF_GRID_ROWS,
        cell_gray_delta: int = FRAME_DIFF_CELL_GRAY_DELTA,
        cell_changed_ratio: float = FRAME_DIFF_CELL_CHANGED_RATIO,
        global_idle_ratio: float = FRAME_DIFF_GLOBAL_IDLE_RATIO,
    ):
        self.cols = cols
        self.rows = rows
        self.cell_gray_delta = cell_gray_delta
        self.cell_changed_ratio = cell_changed_ratio
        self.global_idle_ratio = global_idle_ratio
        # (width, height, grid)；grid shape=(rows, cell_h, cols, cell_w)
        self._prev: tuple[int, int, np.ndarray] | None = None

    def _grid(self, screen: np.ndarray) -> tuple[np.ndarray, int, int, int, int]:
        height, width = screen.shape[0], screen.shape[1]
        cell_w = max(1, width // self.cols)
        cell_h = max(1, height // self.rows)
        usable = screen[: cell_h * self.rows, : cell_w * self.cols]
        luma = usable.astype(np.float32, copy=False) @ _LUMA_WEIGHTS
        grid = luma.reshape(self.rows, cell_h, self.cols, cell_w)
        return grid, width, height, cell_w, cell_h

    def update(self, screen: np.ndarray) -> FrameDiff:
        grid, width, height, cell_w, cell_h = self._grid(screen)
        if self._prev is None or self._prev[0] != width or self._prev[1] != height or self._prev[2].shape != grid.shape:
            changed_cells = np.ones((self.rows, self.cols), dtype=bool)
            changed_ratio = 1.0
            is_idle = False
        else:
            delta = np.abs(grid - self._prev[2])
            changed_pixels = delta > self.cell_gray_delta
            cell_ratio = changed_pixels.mean(axis=(1, 3))  # (rows, cols)
            changed_cells = cell_ratio > self.cell_changed_ratio
            changed_ratio = float(changed_cells.mean())
            is_idle = changed_ratio < self.global_idle_ratio
        self._prev = (width, height, grid)
        return FrameDiff(changed_cells, changed_ratio, is_idle,
                         self.cols, self.rows, cell_w, cell_h, width, height)
