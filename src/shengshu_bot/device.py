from __future__ import annotations

import subprocess
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np


class DeviceError(RuntimeError):
    pass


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
    def start_app(self, package_name: str, activity: str | None = None) -> None: ...
    @abstractmethod
    def stop_app(self, package_name: str) -> None: ...
    @abstractmethod
    def display_size(self) -> tuple[int, int]: ...


class AdbDevice(AndroidDevice):
    def __init__(self, serial: str, adb_path: str = "adb", timeout: float = 15):
        self.serial, self.adb_path, self.timeout = serial, adb_path, timeout

    def command(self, *args: str, binary: bool = False) -> subprocess.CompletedProcess:
        command = [self.adb_path, "-s", self.serial, *args]
        try:
            return subprocess.run(command, check=True, capture_output=True, timeout=self.timeout,
                                  text=not binary)
        except (OSError, subprocess.SubprocessError) as exc:
            raise DeviceError(f"ADB command failed for {self.serial}: {' '.join(command)}: {exc}") from exc

    def is_online(self) -> bool:
        try:
            return self.command("get-state").stdout.strip() == "device"
        except DeviceError:
            return False

    def screenshot(self) -> np.ndarray:
        raw = self.command("exec-out", "screencap", "-p", binary=True).stdout
        image = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise DeviceError("ADB returned an invalid screenshot")
        return image

    def tap(self, x: int, y: int) -> None:
        self.command("shell", "input", "tap", str(x), str(y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None:
        self.command("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(duration_ms))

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
    def start_app(self, package_name: str, activity: str | None = None) -> None:
        with self._lock: self.device.start_app(package_name, activity)
    def stop_app(self, package_name: str) -> None:
        with self._lock: self.device.stop_app(package_name)
    def display_size(self) -> tuple[int, int]:
        with self._lock: return self.device.display_size()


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
    def start_app(self, package_name: str, activity: str | None = None) -> None:
        self.actions.append(("start", package_name, activity))
    def stop_app(self, package_name: str) -> None: self.actions.append(("stop", package_name))
    def display_size(self) -> tuple[int, int]:
        height, width = self.screens[0].shape[:2]
        return width, height
