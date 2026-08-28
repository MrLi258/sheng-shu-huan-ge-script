from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Callable

import numpy as np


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


class PageState(StrEnum):
    HOME = "home"
    SIGNIN_ENTRY = "signin_entry"
    SIGNIN_AVAILABLE = "signin_available"
    SIGNIN_DONE = "signin_done"
    REWARD_POPUP = "reward_popup"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Region:
    x1: float
    y1: float
    x2: float
    y2: float

    def pixels(self, width: int, height: int) -> tuple[int, int, int, int]:
        values = (self.x1, self.y1, self.x2, self.y2)
        if not all(0 <= value <= 1 for value in values) or self.x1 >= self.x2 or self.y1 >= self.y2:
            raise ValueError(f"Invalid normalized region: {values}")
        return (int(self.x1 * width), int(self.y1 * height), int(self.x2 * width), int(self.y2 * height))

    def contains(self, x: int, y: int, width: int, height: int) -> bool:
        x1, y1, x2, y2 = self.pixels(width, height)
        return x1 <= x <= x2 and y1 <= y <= y2


@dataclass(frozen=True)
class TemplateSpec:
    name: str
    file: Path
    state: PageState
    region: Region = Region(0, 0, 1, 1)
    threshold: float = 0.86
    click_offset: tuple[int, int] = (0, 0)


@dataclass(frozen=True)
class MatchResult:
    template_name: str
    confidence: float
    center: tuple[int, int]
    bounds: tuple[int, int, int, int]
    state: PageState


@dataclass(frozen=True)
class TaskResult:
    status: TaskStatus
    message: str
    final_state: PageState = PageState.UNKNOWN
    attempts: int = 0


@dataclass
class TaskContext:
    device: "AndroidDevice"
    vision: "VisionEngine"
    templates: list[TemplateSpec]
    mode: RunMode
    width: int
    height: int
    timeout_seconds: float
    poll_interval_seconds: float
    max_retries: int
    forbidden_regions: list[Region]
    failure_directory: Path
    confirm: Callable[[str], bool] = field(default=lambda _: True)

    def save_failure(self, screen: np.ndarray, name: str) -> Path:
        import cv2
        from datetime import datetime

        self.failure_directory.mkdir(parents=True, exist_ok=True)
        path = self.failure_directory / f"{datetime.now():%Y%m%d-%H%M%S}-{name}.png"
        cv2.imwrite(str(path), screen)
        return path


from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .device import AndroidDevice
    from .vision import VisionEngine

