import subprocess
import shlex
from unittest.mock import patch

import numpy as np

from shengshu_bot.device import AdbDevice, FakeDevice, validate_input_text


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
