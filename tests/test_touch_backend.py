"""spec 008 US1：触控后端纯函数（握手解析 / 坐标映射 / 指令构建）。"""
import pytest

from shengshu_bot.touch import (
    TouchCapability,
    TouchUnavailable,
    build_swipe_commands,
    build_tap_commands,
    map_coordinates,
    parse_greeting,
)

CAP = TouchCapability(10, 720, 1280, 255)


def test_parse_greeting_ok():
    cap = parse_greeting("^ 10 720 1280 255\n$ 255\n")
    assert cap == TouchCapability(10, 720, 1280, 255)


@pytest.mark.parametrize("text", [
    "^ 10 720 1280 255\n",          # 缺 $
    "$ 255\n",                       # 缺 ^
    "^ 10 720 255\n$ 255\n",        # 字段数错
    "^ 10 0 1280 255\n$ 255\n",     # max_x 非法
    "^ 10 720 -1 255\n$ 255\n",     # max_y 非法
])
def test_parse_greeting_invalid(text):
    with pytest.raises(TouchUnavailable):
        parse_greeting(text)


def test_map_coordinates_identity():
    assert map_coordinates(0, 0, CAP, 720, 1280) == (0, 0)
    assert map_coordinates(360, 640, CAP, 720, 1280) == (360, 640)
    assert map_coordinates(719, 1279, CAP, 720, 1280) == (719, 1279)


def test_map_coordinates_scaled():
    small = TouchCapability(10, 360, 640, 255)
    assert map_coordinates(0, 0, small, 720, 1280) == (0, 0)
    assert map_coordinates(719, 1279, small, 720, 1280) == (359, 639)


def test_build_tap_commands():
    assert build_tap_commands(100, 200, CAP, 720, 1280) == "d 0 100 200 1\nu 0\nc\n"


def test_build_swipe_commands():
    got = build_swipe_commands(0, 0, 120, 0, 24, CAP, 720, 1280, step_ms=12)
    expected = (
        "d 0 0 0 1\n"
        "m 0 60 0 1\nw 12\n"
        "m 0 120 0 1\nw 12\n"
        "u 0\nc\n"
    )
    assert got == expected
