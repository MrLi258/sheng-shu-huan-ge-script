from __future__ import annotations

import time
from abc import ABC, abstractmethod

from ..device import DeviceError
from ..models import MatchResult, PageState, RunMode, TaskContext, TaskResult, TaskStatus
from ..vision import VisionError


class Task(ABC):
    @abstractmethod
    def run(self, context: TaskContext) -> TaskResult: ...


class DailySigninTask(Task):
    """Vision-confirmed daily sign-in; never clicks from an unknown page."""

    def _recognize(self, context: TaskContext) -> tuple[object, MatchResult | None]:
        screen = context.device.screenshot()
        return screen, context.vision.recognize(screen, context.templates)

    def _safe_click(self, context: TaskContext, match: MatchResult) -> TaskStatus | None:
        x, y = match.center
        if any(region.contains(x, y, context.width, context.height) for region in context.forbidden_regions):
            raise RuntimeError(f"Safety block: click ({x}, {y}) falls inside a forbidden region")
        if context.mode == RunMode.DRY_RUN:
            return TaskStatus.DRY_RUN
        if context.mode == RunMode.CONFIRM and not context.confirm(
            f"Click {match.template_name} at ({x}, {y})? [y/N] "
        ):
            return TaskStatus.CANCELLED
        context.device.tap(x, y)
        return None

    def run(self, context: TaskContext) -> TaskResult:
        attempts = 0
        last_screen = None
        try:
            while attempts <= context.max_retries:
                deadline = time.monotonic() + context.timeout_seconds
                while time.monotonic() < deadline:
                    last_screen, match = self._recognize(context)
                    if match is None:
                        time.sleep(context.poll_interval_seconds)
                        continue
                    if match.state == PageState.SIGNIN_DONE:
                        return TaskResult(TaskStatus.ALREADY_DONE, "Daily sign-in is already complete", match.state, attempts)
                    if match.state == PageState.HOME:
                        action = self._safe_click(context, match)
                    elif match.state in (PageState.SIGNIN_ENTRY, PageState.SIGNIN_AVAILABLE):
                        action = self._safe_click(context, match)
                    elif match.state == PageState.REWARD_POPUP:
                        action = self._safe_click(context, match)
                        if action is None:
                            return TaskResult(TaskStatus.SUCCESS, "Daily sign-in completed", match.state, attempts)
                    else:
                        action = None
                    if action is not None:
                        return TaskResult(action, f"Stopped before clicking {match.template_name}", match.state, attempts)
                    time.sleep(context.poll_interval_seconds)
                attempts += 1
            if last_screen is not None:
                path = context.save_failure(last_screen, "signin-timeout")
                message = f"Timed out waiting for a known sign-in page; screenshot: {path}"
            else:
                message = "Timed out before receiving a screenshot"
            return TaskResult(TaskStatus.TIMEOUT, message, PageState.UNKNOWN, attempts)
        except (DeviceError, VisionError, RuntimeError) as exc:
            if last_screen is not None:
                path = context.save_failure(last_screen, "signin-failed")
                return TaskResult(TaskStatus.FAILED, f"{exc}; screenshot: {path}", attempts=attempts)
            return TaskResult(TaskStatus.FAILED, str(exc), attempts=attempts)

