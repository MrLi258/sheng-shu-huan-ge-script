from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING, Any, Callable

import numpy as np

from .geometry import NormalizedRegion


class RunMode(StrEnum):
    DRY_RUN = "dry-run"
    CONFIRM = "confirm"
    EXECUTE = "execute"


class TaskStatus(StrEnum):
    SUCCESS = "success"
    ALREADY_DONE = "already_done"
    DRY_RUN = "dry_run"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    FAILED = "failed"
    PREEMPTED = "preempted"
    COMPLETED = "completed"
    WAITING = "waiting"
    SKIPPED = "skipped"


class PreemptionRequested(RuntimeError):
    def __init__(self, reason: str, priority: int):
        self.reason = reason
        self.priority = priority
        super().__init__(f"运行被抢占: {reason} (priority={priority})")


class TaskCancelled(RuntimeError):
    """人工拒绝或安全停止；禁止继续恢复流程中的设备动作。"""


class TaskDeadlineExceeded(RuntimeError):
    """定时任务超过固定结束时间。"""


class PreemptionToken:
    """线程安全的协作式抢占令牌；它本身绝不操作设备。"""

    def __init__(self) -> None:
        self._lock = RLock()
        self._request: tuple[int, str] | None = None

    def request(self, reason: str, priority: int) -> bool:
        with self._lock:
            if self._request is not None and self._request[0] > priority:
                return False
            self._request = (priority, reason)
            return True

    def clear(self) -> None:
        with self._lock:
            self._request = None

    def pending(self) -> tuple[int, str] | None:
        with self._lock:
            return self._request

    def checkpoint(self, *, defer_scheduled: bool = False) -> None:
        request = self.pending()
        if request is not None:
            if defer_scheduled and request[1].startswith('scheduled:'):return
            raise PreemptionRequested(request[1], request[0])


@dataclass(frozen=True)
class TaskResult:
    status: TaskStatus
    message: str
    final_state: str = "unknown"
    attempts: int = 0
    step_results: tuple[Any, ...] = ()
    retry_after_seconds: float | None = None
    home_verified: bool | None = None
    outputs: dict[str, Any] = field(default_factory=dict)


@dataclass
class TaskContext:
    device: "AndroidDevice"
    vision: "VisionEngine"
    mode: RunMode
    width: int
    height: int
    poll_interval_seconds: float
    forbidden_regions: list[NormalizedRegion]
    failure_directory: Path
    confirm: Callable[[str], bool] = field(default=lambda _: True)
    variables: Any = None
    preemption: PreemptionToken = field(default_factory=PreemptionToken)
    ocr_service: Any | None = None
    extension_registry: Any | None = None
    scene_matcher: Any | None = None
    event_sink: Any | None = None
    debug_controller: Any | None = None
    workflow_library: Any | None = None
    interrupt_checkpoint: Any | None = None
    interrupt_drain: Any | None = None
    interrupt_arbiter: Any | None = None
    # 动作前门禁（spec 007 US1）：NestedPopupHandler.action_gate；None 时回退旧行为
    interrupt_action_gate: Any | None = None
    # 任务作用域局域弹窗（expected_popups）：任务开始 push、结束 pop（由装配层绑定到 handler）
    interrupt_push_scoped: Callable[[dict[str, Any]], None] | None = None
    interrupt_pop_scoped: Callable[[list[str]], None] | None = None
    popup_active: bool = False
    frame: dict[str, Any] = field(default_factory=dict)
    interrupt_seconds: float = 0.0
    automation_blocked: bool = False
    execution_deadline: Any | None = None
    choose_scene: Callable[[list[dict[str, Any]]], int | None] | None = None
    report_progress: Callable[[str, int | None, int | None, int | None, str], None] = field(default=lambda *_: None)
    last_reader_text: str = ""
    screen_revision: int = 0
    last_screen: np.ndarray | None = None
    # 共享帧源（装配层注入，spec 007）；None 时退化为直接 device.screenshot()（旧行为，供单元测试/CLI）
    frame_source: Any | None = None

    def screenshot(self) -> np.ndarray:
        return self._capture(lossless=False)

    def screenshot_lossless(self) -> np.ndarray:
        # 颜色敏感识别（窄容差 color_filter）专用：绕过帧源 JPEG（4:2:0），取无损 screencap
        return self._capture(lossless=True)

    def _capture(self, lossless: bool) -> np.ndarray:
        if self.frame_source is not None:
            snapshot = (self.frame_source.capture_lossless() if lossless
                        else self.frame_source.capture())
            screen = snapshot.screen
            self.screen_revision = snapshot.revision
        else:
            screen = self.device.screenshot()
            self.screen_revision += 1
        self.last_screen = screen
        if self.event_sink is not None:
            import base64, cv2
            ok, encoded = cv2.imencode(".png", screen)
            if ok:self.event_sink.publish("screenshot", revision=self.screen_revision,
                image="data:image/png;base64,"+base64.b64encode(encoded).decode())
        return screen

    def invalidate_visual_state(self) -> None:
        # 帧源模式下 revision 由 FrameSource 权威管理，这里只丢弃缓存帧
        if self.frame_source is None:
            self.screen_revision += 1
        self.last_screen = None

    def save_failure(self, screen: np.ndarray, name: str) -> Path:
        import cv2
        from datetime import datetime

        self.failure_directory.mkdir(parents=True, exist_ok=True)
        path = self.failure_directory / f"{datetime.now():%Y%m%d-%H%M%S}-{name}.png"
        cv2.imwrite(str(path), screen)
        return path


if TYPE_CHECKING:
    from .device import AndroidDevice
    from .vision import VisionEngine

