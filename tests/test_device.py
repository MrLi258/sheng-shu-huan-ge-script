import subprocess
from unittest.mock import patch

import numpy as np

from shengshu_bot.device import AdbDevice, FakeDevice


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
