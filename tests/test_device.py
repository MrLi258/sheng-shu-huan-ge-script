import subprocess
import shlex
from unittest.mock import patch

import cv2
import numpy as np
import pytest

from shengshu_bot.device import AdbDevice, DeviceError, FakeDevice, validate_input_text


def _png_bytes():
    ok, buf = cv2.imencode(".png", np.zeros((1280, 720, 3), dtype=np.uint8))
    assert ok
    return buf.tobytes()


def test_binary_command_timeout_message_never_contains_image_bytes():
    # 截图超时：TimeoutExpired.stdout 携带部分 PNG 字节，异常消息不得解码成乱码
    png = _png_bytes()
    cmd = ["adb", "-s", "emulator-5556", "exec-out", "screencap", "-p"]
    timeout = subprocess.TimeoutExpired(cmd=cmd, timeout=15, output=png, stderr=b"")
    device = AdbDevice("emulator-5556")
    with patch("shengshu_bot.device.subprocess.run", side_effect=timeout):
        with pytest.raises(DeviceError) as exc_info:
            device.command("exec-out", "screencap", "-p", binary=True)
    message = str(exc_info.value)
    assert "\ufffd" not in message                    # 无 UTF-8 替换乱码
    assert "emulator-5556" in message and "screencap" in message
    assert "timed out" in message
    assert len(message) < 600                         # 不再塞入数 KB 图像


def test_text_command_keeps_readable_stderr():
    cmd = ["adb", "-s", "d", "get-state"]
    err = subprocess.CalledProcessError(1, cmd, output="", stderr="device not found")
    device = AdbDevice("d")
    with patch("shengshu_bot.device.subprocess.run", side_effect=err):
        with pytest.raises(DeviceError) as exc_info:
            device.command("get-state")
    assert "device not found" in str(exc_info.value)


def test_screenshot_retries_through_transient_timeouts():
    device = AdbDevice("d", retry_backoff=0.0)
    sleeps = []
    device._sleep = sleeps.append
    png = _png_bytes()
    attempts = {"n": 0}

    def fake_command(*args, **kwargs):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise DeviceError("timed out after 15 seconds")
        return subprocess.CompletedProcess([], 0, stdout=png, stderr=b"")

    device.command = fake_command
    image = device.screenshot()
    assert image.shape == (1280, 720, 3)
    assert attempts["n"] == 3
    assert len(sleeps) == 2                           # 每次失败后退避


def test_screenshot_retries_on_invalid_image_then_succeeds():
    device = AdbDevice("d", retry_backoff=0.0)
    device._sleep = lambda _: None
    png = _png_bytes()
    payloads = [b"not-a-png", png]

    def fake_command(*args, **kwargs):
        return subprocess.CompletedProcess([], 0, stdout=payloads.pop(0), stderr=b"")

    device.command = fake_command
    image = device.screenshot()
    assert image.shape == (1280, 720, 3)


def test_screenshot_exhausts_attempts_and_raises_clean_error():
    device = AdbDevice("d", screenshot_max_attempts=3, retry_backoff=0.0)
    device._sleep = lambda _: None
    attempts = {"n": 0}

    def fake_command(*args, **kwargs):
        attempts["n"] += 1
        raise DeviceError("timed out after 15 seconds")

    device.command = fake_command
    with pytest.raises(DeviceError) as exc_info:
        device.screenshot()
    assert attempts["n"] == 3
    assert "\ufffd" not in str(exc_info.value)


def test_tap_is_not_retried_on_failure():
    # 写操作有副作用，失败必须立即抛出，禁止自动重试
    device = AdbDevice("d")
    calls = {"n": 0}

    def fake_command(*args, **kwargs):
        calls["n"] += 1
        raise DeviceError("boom")

    device.command = fake_command
    with pytest.raises(DeviceError):
        device.tap(1, 2)
    assert calls["n"] == 1


def test_adb_always_includes_serial():
    completed = subprocess.CompletedProcess([], 0, stdout="device\n", stderr="")
    with patch("shengshu_bot.device.subprocess.run", return_value=completed) as run:
        assert AdbDevice("127.0.0.1:5555").is_online()
    command = run.call_args.args[0]
    assert command[:3] == ["adb", "-s", "127.0.0.1:5555"]


def test_fake_device_records_actions():
    device = FakeDevice([np.zeros((1280, 720, 3), dtype=np.uint8)])
    device.tap(10, 20)
    device.swipe(1, 2, 3, 4, 500)
    assert device.actions == [("tap", 10, 20), ("swipe", 1, 2, 3, 4, 500)]


def test_adb_text_input_quotes_remote_shell_and_preserves_literal_percent_s():
    completed=subprocess.CompletedProcess([],0,stdout="",stderr="")
    with patch("shengshu_bot.device.subprocess.run",return_value=completed) as run:
        AdbDevice("device").input_text("a b'c%sd$e\\f",True,"tab")
    commands=[call.args[0][3:] for call in run.call_args_list]
    assert commands[0]==["shell","input","keyevent","KEYCODE_CLEAR"]
    assert commands[-1]==["shell","input","keyevent","KEYCODE_TAB"]
    assert commands[1:-1]==[["shell","input text "+shlex.quote(x)] for x in ("a%sb'c","%","s","d$e\\f")]


def test_text_input_validation_and_fake_action():
    import pytest
    device=FakeDevice([np.zeros((1280,720,3),dtype=np.uint8)])
    device.input_text("demo@example.com",False,"enter")
    assert device.actions==[("input-text","demo@example.com",False,"enter")]
    for value in ("中","line\n", "x"*1025):
        with pytest.raises(ValueError):validate_input_text(value)


def test_screenshot_empty_raw_raises_device_error_not_cv2():
    # screencap 退出码 0 但 stdout 为空：imdecode 会抛 !buf.empty()，
    # 必须先拦为空、重试耗尽后抛 DeviceError（不向外冒 cv2.error）
    device = AdbDevice("d", screenshot_max_attempts=2, retry_backoff=0.0)
    device._sleep = lambda _: None
    device.command = lambda *a, **k: subprocess.CompletedProcess(
        [], 0, stdout=b"", stderr=b"")
    with pytest.raises(DeviceError) as exc_info:
        device.screenshot()
    assert "空数据" in str(exc_info.value)


def test_screenshot_wraps_cv2_error_and_retries(monkeypatch):
    # imdecode 偶发抛 cv2.error 时应进入重试并能恢复，而非穿透重试逻辑
    device = AdbDevice("d", screenshot_max_attempts=2, retry_backoff=0.0)
    device._sleep = lambda _: None
    good = np.zeros((1280, 720, 3), np.uint8)
    calls = {"n": 0}

    def fake_decode(buf, flags):
        calls["n"] += 1
        if calls["n"] == 1:
            raise cv2.error("OpenCV ... !buf.empty() in cv::imdecode_")
        return good

    device.command = lambda *a, **k: subprocess.CompletedProcess(
        [], 0, stdout=_png_bytes(), stderr=b"")
    monkeypatch.setattr(cv2, "imdecode", fake_decode)
    image = device.screenshot()
    assert image.shape == (1280, 720, 3)
    assert calls["n"] == 2
