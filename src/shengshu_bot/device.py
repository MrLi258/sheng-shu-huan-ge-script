from __future__ import annotations

import subprocess
import threading
import shlex
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np


class DeviceError(RuntimeError):
    pass


# 截图（幂等只读）在瞬时 ADB 超时/坏帧时的有限重试；写操作（tap/swipe 等）不重试
SCREENSHOT_MAX_ATTEMPTS = 3
SCREENSHOT_RETRY_BACKOFF_SECONDS = 0.5


def _human_output(detail, *, limit: int = 500) -> str:
    """把 ADB 异常携带的 stdout/stderr 安全转成可写入日志的短文本。

    二进制（如 screencap 的 PNG 字节）绝不解码拼入异常消息，只报告字节数，
    避免日志被数万替换字符/乱码污染。
    """
    if not detail:
        return ""
    if isinstance(detail, bytes):
        try:
            text = detail.decode("utf-8")
        except UnicodeDecodeError:
            return f"<{len(detail)} bytes 非文本输出已省略>"
    else:
        text = str(detail)
    text = text.strip()
    if not text:
        return ""
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    if printable / len(text) < 0.9:
        kind = len(detail) if isinstance(detail, bytes) else len(text)
        unit = "bytes" if isinstance(detail, bytes) else "字符"
        return f"<非文本输出已省略，{kind} {unit}>"
    return text[-limit:]


def validate_swipe_release(raw):
    """Validate the optional second drag without tightening legacy swipe limits."""
    if 'release_point' not in raw:return
    point=raw['release_point']
    if raw.get('tap_at_end'):raise ValueError('终点点击与拖至安全位置释放不能同时启用')
    if not isinstance(point,dict) or set(point)!={'x','y'} or any(type(point[k]) is not int or not 0<=point[k]<limit for k,limit in (('x',720),('y',1280))):
        raise ValueError('安全释放点必须为有效像素坐标（X 0～719，Y 0～1279）')
    if point==raw.get('end'):raise ValueError('安全释放点不能与主滑动终点相同')
    duration=raw.get('release_duration_ms',500)
    if type(duration) is not int or not 1<=duration<=10000:raise ValueError('释放拖动时长必须为 1～10000 毫秒整数')


class AndroidDevice(ABC):
    @abstractmethod
    def is_online(self) -> bool: ...
    @abstractmethod
    def screenshot(self) -> np.ndarray: ...
    @abstractmethod
    def tap(self, x: int, y: int) -> None: ...
    @abstractmethod
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None: ...
    @abstractmethod
    def input_text(self, value: str, clear_existing: bool = True, submit: str = "none") -> None: ...
    @abstractmethod
    def start_app(self, package_name: str, activity: str | None = None) -> None: ...
    @abstractmethod
    def stop_app(self, package_name: str) -> None: ...
    @abstractmethod
    def display_size(self) -> tuple[int, int]: ...


class AdbDevice(AndroidDevice):
    def __init__(self, serial: str, adb_path: str = "adb", timeout: float = 15,
                 screenshot_max_attempts: int = SCREENSHOT_MAX_ATTEMPTS,
                 retry_backoff: float = SCREENSHOT_RETRY_BACKOFF_SECONDS,
                 sleep=None):
        self.serial, self.adb_path, self.timeout = serial, adb_path, timeout
        self.screenshot_max_attempts = max(1, screenshot_max_attempts)
        self.retry_backoff = retry_backoff
        self._sleep = sleep or time.sleep

    def command(self, *args: str, binary: bool = False) -> subprocess.CompletedProcess:
        command = [self.adb_path, "-s", self.serial, *args]
        try:
            return subprocess.run(command, check=True, capture_output=True, timeout=self.timeout,
                                  text=not binary)
        except (OSError, subprocess.SubprocessError) as exc:
            # binary（截图）通道的 stdout 是图像字节，绝不拼进消息；只取可能含 adb 文本错误的 stderr
            detail = getattr(exc, "stderr", None)
            if not binary and not detail:
                detail = getattr(exc, "stdout", None)
            safe = _human_output(detail)
            message = f"ADB command failed for {self.serial}: {' '.join(command)}: {exc}"
            if safe:
                message += f": {safe}"
            raise DeviceError(message) from exc

    def is_online(self) -> bool:
        try:
            return self.command("get-state").stdout.strip() == "device"
        except DeviceError:
            return False

    def screenshot(self) -> np.ndarray:
        # 截图是幂等只读操作：瞬时 ADB 超时/坏帧做有限次线性退避重试，避免一次卡顿即停机
        last_error: Exception | None = None
        for attempt in range(1, self.screenshot_max_attempts + 1):
            try:
                raw = self.command("exec-out", "screencap", "-p", binary=True).stdout
                if not raw:
                    last_error = DeviceError("ADB 截图返回空数据")
                else:
                    image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
                    if image is not None:
                        return image
                    last_error = DeviceError("ADB 返回了无法解码的截图")
            except DeviceError as exc:
                last_error = exc
            except cv2.error as exc:
                last_error = DeviceError(f"ADB 截图解码失败: {exc}")
            if attempt < self.screenshot_max_attempts:
                self._sleep(self.retry_backoff * attempt)
        raise DeviceError(f"截图连续 {self.screenshot_max_attempts} 次失败: {last_error}") from last_error

    def tap(self, x: int, y: int) -> None:
        self.command("shell", "input", "tap", str(x), str(y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None:
        self.command("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms))

    def input_text(self, value: str, clear_existing: bool = True, submit: str = "none") -> None:
        validate_input_text(value, submit)
        if clear_existing:self.command("shell", "input", "keyevent", "KEYCODE_CLEAR")
        # Quote for Android's remote shell and split its reserved %s space escape.
        for chunk in _text_chunks(value):
            self.command("shell", f"input text {shlex.quote(chunk.replace(' ', '%s'))}")
        if submit != "none":self.command("shell", "input", "keyevent", "KEYCODE_"+submit.upper())

    def start_app(self, package_name: str, activity: str | None = None) -> None:
        if activity:
            self.command("shell", "am", "start", "-n", f"{package_name}/{activity}")
        else:
            self.command("shell", "monkey", "-p", package_name, "-c", "android.intent.category.LAUNCHER", "1")

    def stop_app(self, package_name: str) -> None:
        self.command("shell", "am", "force-stop", package_name)

    def display_size(self) -> tuple[int, int]:
        output = self.command("shell", "wm", "size").stdout
        try:
            size = output.strip().split()[-1]
            width, height = size.split("x")
            return int(width), int(height)
        except (ValueError, IndexError) as exc:
            raise DeviceError(f"Cannot parse display size: {output!r}") from exc


class SynchronizedDevice(AndroidDevice):
    """串行化执行线程和监控线程的全部设备调用。"""

    def __init__(self, device: AndroidDevice):
        self.device = device
        self.serial = getattr(device, "serial", device.__class__.__name__)
        self._lock = threading.RLock()

    def is_online(self) -> bool:
        with self._lock: return self.device.is_online()
    def screenshot(self) -> np.ndarray:
        with self._lock: return self.device.screenshot()
    def tap(self, x: int, y: int) -> None:
        with self._lock: self.device.tap(x, y)
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None:
        with self._lock: self.device.swipe(x1, y1, x2, y2, duration_ms)
    def input_text(self, value: str, clear_existing: bool = True, submit: str = "none") -> None:
        with self._lock:self.device.input_text(value,clear_existing,submit)
    def start_app(self, package_name: str, activity: str | None = None) -> None:
        with self._lock: self.device.start_app(package_name, activity)
    def stop_app(self, package_name: str) -> None:
        with self._lock: self.device.stop_app(package_name)
    def display_size(self) -> tuple[int, int]:
        with self._lock: return self.device.display_size()


class FastTouchDevice(AndroidDevice):
    """触控加速装饰器（spec 008 US1）。

    tap/swipe 优先走常驻触控后端；后端在写入前不可用（TouchUnavailable）时，仅当
    allow_fallback=True 才回退 inner(adb)，allow_fallback=False（默认）则直接上抛；
    写入中途结果不确定（TouchInjectionError）则一律直接上抛——不回退、不重试，避免重复点击。
    backend 为 None 时完全等同 inner。
    """

    def __init__(self, device: AndroidDevice, backend=None, allow_fallback: bool = False):
        self.device = device
        self.backend = backend
        self.allow_fallback = allow_fallback
        self.serial = getattr(device, "serial", device.__class__.__name__)

    def start(self) -> "FastTouchDevice":
        if self.backend is not None and hasattr(self.backend, "start"):
            self.backend.start()
        return self

    def close(self, timeout: float = 5.0) -> None:
        if self.backend is not None and hasattr(self.backend, "close"):
            self.backend.close(timeout)

    def is_online(self) -> bool: return self.device.is_online()
    def screenshot(self) -> np.ndarray: return self.device.screenshot()

    def tap(self, x: int, y: int) -> None:
        from .touch import TouchUnavailable
        if self.backend is None:
            self.device.tap(x, y); return
        try:
            self.backend.tap(x, y)
        except TouchUnavailable:
            if not self.allow_fallback:
                raise
            self.device.tap(x, y)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None:
        from .touch import TouchUnavailable
        if self.backend is None:
            self.device.swipe(x1, y1, x2, y2, duration_ms); return
        try:
            self.backend.swipe(x1, y1, x2, y2, duration_ms)
        except TouchUnavailable:
            if not self.allow_fallback:
                raise
            self.device.swipe(x1, y1, x2, y2, duration_ms)

    def input_text(self, value: str, clear_existing: bool = True, submit: str = "none") -> None:
        self.device.input_text(value, clear_existing, submit)
    def start_app(self, package_name: str, activity: str | None = None) -> None:
        self.device.start_app(package_name, activity)
    def stop_app(self, package_name: str) -> None:
        self.device.stop_app(package_name)
    def display_size(self) -> tuple[int, int]:
        return self.device.display_size()


@dataclass
class FakeDevice(AndroidDevice):
    screens: list[np.ndarray]
    online: bool = True
    actions: list[tuple] = field(default_factory=list)
    _index: int = 0
    advance_on_action: bool = False

    def is_online(self) -> bool: return self.online
    def screenshot(self) -> np.ndarray:
        if not self.online: raise DeviceError("Fake device is offline")
        if not self.screens: raise DeviceError("No fake screenshots configured")
        screen = self.screens[min(self._index, len(self.screens) - 1)].copy()
        if not self.advance_on_action:
            self._index += 1
        return screen
    def _advance(self) -> None:
        if self.advance_on_action and self._index < len(self.screens) - 1:
            self._index += 1
    def tap(self, x: int, y: int) -> None:
        if not self.online: raise DeviceError("Fake device is offline")
        self.actions.append(("tap", x, y)); self._advance()
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None:
        if not self.online: raise DeviceError("Fake device is offline")
        self.actions.append(("swipe", x1, y1, x2, y2, duration_ms)); self._advance()
    def input_text(self, value: str, clear_existing: bool = True, submit: str = "none") -> None:
        if not self.online:raise DeviceError("Fake device is offline")
        validate_input_text(value,submit)
        self.actions.append(("input-text",value,clear_existing,submit));self._advance()
    def start_app(self, package_name: str, activity: str | None = None) -> None:
        self.actions.append(("start", package_name, activity))
    def stop_app(self, package_name: str) -> None: self.actions.append(("stop", package_name))
    def display_size(self) -> tuple[int, int]:
        height, width = self.screens[0].shape[:2]
        return width, height


def validate_input_text(value: str, submit: str = "none") -> None:
    if not isinstance(value,str):raise ValueError("文本输入值必须是字符串")
    if len(value)>1024:raise ValueError("文本输入最多 1024 个字符")
    if any(not 0x20<=ord(char)<=0x7e for char in value):raise ValueError("文本输入第一版仅支持可打印 ASCII 字符")
    if submit not in {"none","enter","tab"}:raise ValueError("文本输入提交方式必须为 none、enter 或 tab")


def _text_chunks(value: str) -> tuple[str,...]:
    chunks=[]
    while "%s" in value:
        before,value=value.split("%s",1)
        if before:chunks.append(before)
        chunks.extend(("%","s"))
    if value:chunks.append(value)
    return tuple(chunks)
