from pathlib import Path

import cv2
import numpy as np
import pytest

from shengshu_bot.device import FakeDevice
from shengshu_bot.models import PageState, Region, RunMode, TaskContext, TaskStatus, TemplateSpec
from shengshu_bot.tasks import DailySigninTask
from shengshu_bot.vision import VisionEngine


def make_template(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 255, (24, 32, 3), dtype=np.uint8)


def build_context(tmp_path: Path, states: list[PageState], mode=RunMode.EXECUTE, confirm=lambda _: True,
                  forbidden=None) -> TaskContext:
    templates, screens = [], []
    for index, state in enumerate(states):
        template = make_template(index + 1)
        file = tmp_path / f"{state.value}-{index}.png"
        cv2.imwrite(str(file), template)
        screen = np.zeros((1280, 720, 3), dtype=np.uint8)
        x, y = 100 + index * 100, 200
        screen[y:y + 24, x:x + 32] = template
        templates.append(TemplateSpec(f"{state.value}-{index}", file, state, threshold=0.99))
        screens.append(screen)
    return TaskContext(
        FakeDevice(screens), VisionEngine(), templates, mode, 720, 1280, 1.0, 0,
        0, forbidden or [], tmp_path / "failures", confirm,
    )


def test_normal_signin_flow(tmp_path: Path):
    context = build_context(tmp_path, [PageState.HOME, PageState.SIGNIN_AVAILABLE, PageState.REWARD_POPUP])
    result = DailySigninTask().run(context)
    assert result.status == TaskStatus.SUCCESS
    assert len(context.device.actions) == 3


def test_already_done(tmp_path: Path):
    context = build_context(tmp_path, [PageState.SIGNIN_DONE])
    assert DailySigninTask().run(context).status == TaskStatus.ALREADY_DONE
    assert context.device.actions == []


@pytest.mark.parametrize("mode,confirm,status", [
    (RunMode.DRY_RUN, lambda _: True, TaskStatus.DRY_RUN),
    (RunMode.CONFIRM, lambda _: False, TaskStatus.CANCELLED),
])
def test_non_executing_modes(tmp_path: Path, mode, confirm, status):
    context = build_context(tmp_path, [PageState.HOME], mode, confirm)
    assert DailySigninTask().run(context).status == status
    assert context.device.actions == []


def test_forbidden_click_is_blocked(tmp_path: Path):
    context = build_context(tmp_path, [PageState.HOME], forbidden=[Region(0, 0, 0.5, 0.5)])
    result = DailySigninTask().run(context)
    assert result.status == TaskStatus.FAILED
    assert "Safety block" in result.message
    assert context.device.actions == []


def test_unknown_page_times_out_and_saves_screenshot(tmp_path: Path):
    context = build_context(tmp_path, [PageState.HOME])
    context.templates = []
    context.timeout_seconds = 0.01
    result = DailySigninTask().run(context)
    assert result.status == TaskStatus.TIMEOUT
    assert list((tmp_path / "failures").glob("*.png"))


def test_offline_device_fails_without_clicking(tmp_path: Path):
    context = build_context(tmp_path, [PageState.HOME])
    context.device.online = False
    assert DailySigninTask().run(context).status == TaskStatus.FAILED
