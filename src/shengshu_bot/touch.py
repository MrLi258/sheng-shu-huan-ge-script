"""常驻触控注入后端（spec 008 US1）。

通过 app_process 在设备端常驻运行 MaaTouch（minitouch 协议兼容实现），主机经该进程的
stdin 下发触控指令、stdout 读取启动握手，避免每次点击都新起一次 `adb shell input`。

设计与 frame.StreamFrameSource 对称：独立部署/保活/重连，失败语义严格区分
"未注入（可回退 adb）" 与 "注入不确定（禁止重试，防重复点击）"。
"""
from __future__ import annotations

import queue
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from .device import DeviceError

# 设备端安装位置（APK/dex，经 CLASSPATH 加载，无需可执行权限）
REMOTE_PATH = "/data/local/tmp/maatouch"
APP_MAIN = "com.shxyke.MaaTouch.App"
GREETING_TIMEOUT = 20.0
# swipe 插值步长（ms）：越小越平滑、指令越多
SWIPE_STEP_MS = 12
# 看门狗重连参数
RECONNECT_MAX_CONSECUTIVE = 5
RECONNECT_BACKOFF = 1.0


class TouchUnavailable(DeviceError):
    """触控后端当前不可用且本次尚未注入；调用方可安全改用 adb input（情形 B）。"""


class TouchInjectionError(DeviceError):
    """注入结果不确定（写入中途失败）；调用方不得重试或换通道（情形 C）。"""


@dataclass
class TouchCapability:
    max_contacts: int
    max_x: int
    max_y: int
    max_pressure: int


@dataclass
class TouchHealth:
    state: str = "stopped"
    connected: bool = False
    reconnect_count: int = 0
    fallback_count: int = 0
    last_command_at: float = 0.0


@dataclass
class TouchStats:
    command_count: int = 0
    fallback_count: int = 0
    uncertain_count: int = 0
    reconnect_count: int = 0


# ---------------------------------------------------------------------------
# 纯函数（可单测）
# ---------------------------------------------------------------------------

def parse_greeting(text: str) -> TouchCapability:
    """解析 MaaTouch 启动握手：`^ <contacts> <max_x> <max_y> <max_pressure>` 与 `$ ...`。"""
    cap_line = next((ln for ln in text.splitlines() if ln.startswith("^")), None)
    end_line = next((ln for ln in text.splitlines() if ln.startswith("$")), None)
    if not cap_line or not end_line:
        raise TouchUnavailable(f"触控后端握手不完整: {text!r}")
    parts = cap_line.split()
    if len(parts) != 5:
        raise TouchUnavailable(f"触控后端能力行格式错误: {cap_line!r}")
    try:
        cap = TouchCapability(int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4]))
    except ValueError as exc:
        raise TouchUnavailable(f"触控后端能力值非法: {cap_line!r}") from exc
    if cap.max_x <= 0 or cap.max_y <= 0 or cap.max_contacts <= 0:
        raise TouchUnavailable(f"触控后端能力值不可信: {cap_line!r}")
    return cap


def map_coordinates(x: int, y: int, cap: TouchCapability,
                     screen_w: int, screen_h: int) -> tuple[int, int]:
    """屏幕像素坐标 → 触控面板坐标。MaaTouch 报告的 max_* 为尺寸量，按 /screen 缩放并夹紧。"""
    tx = int(round(x * cap.max_x / screen_w))
    ty = int(round(y * cap.max_y / screen_h))
    tx = max(0, min(cap.max_x - 1, tx))
    ty = max(0, min(cap.max_y - 1, ty))
    return tx, ty


def _pressure(cap: TouchCapability) -> int:
    # MaaTouch 经 Java InputManager 注入，pressure 仅为元数据，非零即可。
    return max(1, min(1, cap.max_pressure))


def build_tap_commands(x: int, y: int, cap: TouchCapability,
                       screen_w: int, screen_h: int, contact: int = 0) -> str:
    tx, ty = map_coordinates(x, y, cap, screen_w, screen_h)
    p = _pressure(cap)
    return f"d {contact} {tx} {ty} {p}\nu {contact}\nc\n"


def build_swipe_commands(x1: int, y1: int, x2: int, y2: int, duration_ms: int,
                         cap: TouchCapability, screen_w: int, screen_h: int,
                         contact: int = 0, step_ms: int = SWIPE_STEP_MS) -> str:
    n = max(2, int(round(max(1, duration_ms) / step_ms)))
    step_actual = max(1, int(round(duration_ms / n)))
    sx, sy = map_coordinates(x1, y1, cap, screen_w, screen_h)
    ex, ey = map_coordinates(x2, y2, cap, screen_w, screen_h)
    p = _pressure(cap)
    lines = [f"d {contact} {sx} {sy} {p}"]
    for i in range(1, n + 1):
        t = i / n
        mx = int(round(sx + (ex - sx) * t))
        my = int(round(sy + (ey - sy) * t))
        lines.append(f"m {contact} {mx} {my} {p}")
        lines.append(f"w {step_actual}")
    lines.append(f"u {contact}")
    lines.append("c")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# 后端协议与 MaaTouch 实现
# ---------------------------------------------------------------------------

class TouchBackend(Protocol):
    def start(self) -> "TouchBackend": ...
    def tap(self, x: int, y: int) -> None: ...
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None: ...
    def health(self) -> TouchHealth: ...
    def stats(self) -> TouchStats: ...
    def close(self, timeout: float = 5.0) -> None: ...


class MaaTouchBackend:
    """app_process + MaaTouch 常驻触控后端。"""

    def __init__(self, serial: str, adb_path: str = "adb", *,
                 width: int = 720, height: int = 1280,
                 assets_dir: Path | str = Path("assets/runtime/maatouch"),
                 clock: Callable[[], float] = time.monotonic,
                 on_event: Callable[[str, dict], None] | None = None):
        self.serial, self.adb_path = serial, adb_path
        self.width, self.height = width, height
        self.assets_dir = Path(assets_dir)
        self._clock = clock
        self._on_event = on_event
        self._proc: subprocess.Popen | None = None
        self._cap: TouchCapability | None = None
        self._lock = threading.RLock()
        self._health = TouchHealth()
        self._stats = TouchStats()
        self._stop_watchdog = threading.Event()
        self._watchdog: threading.Thread | None = None

    # -- 装配/生命周期 -----------------------------------------------------

    def start(self) -> "MaaTouchBackend":
        with self._lock:
            self._deploy()
            self._open_connection()
            self._stop_watchdog.clear()
            self._watchdog = threading.Thread(target=self._watchdog_loop, name="maatouch-watchdog",
                                              daemon=True)
            self._watchdog.start()
        return self

    def close(self, timeout: float = 5.0) -> None:
        self._stop_watchdog.set()
        with self._lock:
            proc = self._proc
            self._proc = None
            self._set_state("stopped", False)
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except OSError:
                pass
            proc.terminate()
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._adb("shell", "pkill", "-f", APP_MAIN, check=False)

    # -- 动作 --------------------------------------------------------------

    def tap(self, x: int, y: int) -> None:
        self._write(build_tap_commands(x, y, self._require_cap(), self.width, self.height))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None:
        self._write(build_swipe_commands(x1, y1, x2, y2, duration_ms,
                                         self._require_cap(), self.width, self.height))

    def health(self) -> TouchHealth:
        with self._lock:
            h = self._health
            return TouchHealth(h.state, h.connected, h.reconnect_count,
                               h.fallback_count, h.last_command_at)

    def stats(self) -> TouchStats:
        with self._lock:
            s = self._stats
            return TouchStats(s.command_count, s.fallback_count,
                              s.uncertain_count, s.reconnect_count)

    # -- 内部 --------------------------------------------------------------

    def _require_cap(self) -> TouchCapability:
        if self._cap is None:
            raise TouchUnavailable("触控后端尚未完成握手")
        return self._cap

    def _write(self, payload: str) -> None:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                # 写入前确认进程已不在 → 本次未注入，可安全回退（情形 B）
                self._note_fallback()
                raise TouchUnavailable("触控后端进程未运行")
            try:
                assert proc.stdin is not None
                proc.stdin.write(payload)
                proc.stdin.flush()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                # 写入中途失败，无法确认是否送达 → 不重试（情形 C）
                with self._lock:
                    self._stats.uncertain_count += 1
                self._emit("touch-injection-uncertain", {"reason": str(exc)})
                self._set_state("reconnecting", False)
                raise TouchInjectionError(f"触控注入结果不确定: {exc}") from exc
            self._stats.command_count += 1
            self._health.last_command_at = self._clock()

    def _deploy(self) -> None:
        src = self.assets_dir / "maatouch"
        if not src.exists():
            raise TouchUnavailable(f"缺少 MaaTouch 二进制: {src}")
        self._adb("push", str(src), REMOTE_PATH)

    def _open_connection(self) -> None:
        shell_cmd = f"CLASSPATH={REMOTE_PATH} app_process / {APP_MAIN}"
        try:
            self._proc = subprocess.Popen(
                [self.adb_path, "-s", self.serial, "shell", shell_cmd],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1)
        except OSError as exc:
            raise TouchUnavailable(f"启动 MaaTouch 失败: {exc}") from exc
        greeting = self._read_greeting(self._proc)
        self._cap = parse_greeting(greeting)
        self._set_state("healthy", True)
        self._emit("touch-source-state", {"state": "healthy", "connected": True})

    def _read_greeting(self, proc: subprocess.Popen) -> str:
        lines: queue.Queue[str] = queue.Queue()

        def reader() -> None:
            assert proc.stdout is not None
            for line in proc.stdout:
                lines.put(line)

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        out: list[str] = []
        deadline = self._clock() + GREETING_TIMEOUT
        for _ in range(2):
            remaining = deadline - self._clock()
            if remaining <= 0:
                break
            try:
                out.append(lines.get(timeout=remaining))
            except queue.Empty:
                break
        return "".join(out)

    def _watchdog_loop(self) -> None:
        consecutive = 0
        while not self._stop_watchdog.is_set():
            self._stop_watchdog.wait(1.0)
            with self._lock:
                proc = self._proc
            if proc is None:
                continue
            if proc.poll() is None:
                consecutive = 0
                continue
            # 进程退出：尝试重连；期间动作回退 adb
            self._set_state("reconnecting", False)
            if consecutive >= RECONNECT_MAX_CONSECUTIVE:
                self._set_state("fallback", False)
                continue
            consecutive += 1
            time.sleep(RECONNECT_BACKOFF)
            try:
                with self._lock:
                    self._open_connection()
                self._health.reconnect_count += 1
                self._stats.reconnect_count += 1
                consecutive = 0
            except TouchUnavailable:
                pass

    def _note_fallback(self) -> None:
        self._health.fallback_count += 1
        self._stats.fallback_count += 1
        self._emit("touch-fallback", {"reason": "backend-not-running"})

    def _adb(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        cmd = [self.adb_path, "-s", self.serial, *args]
        try:
            return subprocess.run(cmd, check=check, capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError) as exc:
            if not check:
                return subprocess.CompletedProcess(cmd, 1)
            raise TouchUnavailable(f"MaaTouch adb 调用失败 {' '.join(args)}: {exc}") from exc

    def _set_state(self, state: str, connected: bool) -> None:
        with self._lock:
            self._health.state = state
            self._health.connected = connected

    def _emit(self, event: str, payload: dict) -> None:
        if self._on_event:
            try:
                self._on_event(event, payload)
            except Exception:
                pass
