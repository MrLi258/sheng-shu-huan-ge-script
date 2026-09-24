"""只读运行时健康：从执行上下文提取帧源与常驻触控后端的健康/统计。

纯序列化逻辑，不注入任何设备动作；供工作台 ``GET /api/v1/runtime/health`` 复用，
也便于在不启动线程的情况下做确定性单元测试。
"""

from dataclasses import asdict
from typing import Any


def touch_backend(context: Any) -> Any | None:
    """从设备装饰器链中取出常驻触控后端。

    装配链为 SynchronizedDevice(FastTouchDevice(AdbDevice, backend|None))；
    也兼容直接拿到 FastTouchDevice 或没有常驻后端的设备。
    """
    device = getattr(context, "device", None)
    backend = getattr(device, "backend", None)
    if backend is None and device is not None:
        inner = getattr(device, "device", None)
        if inner is not None:
            backend = getattr(inner, "backend", None)
    return backend


def describe_runtime(context: Any) -> dict | None:
    """返回单个运行时上下文的帧源/触控健康；两者都没有时返回 None。"""
    if context is None:
        return None
    entry: dict = {}

    frame_source = getattr(context, "frame_source", None)
    if frame_source is not None:
        frame = {"kind": type(frame_source).__name__,
                 "stats": asdict(frame_source.stats())}
        health = getattr(frame_source, "health", None)
        if callable(health):
            try:
                frame["health"] = asdict(health())
            except Exception:
                pass
        entry["frame"] = frame

    backend = touch_backend(context)
    if backend is not None:
        entry["touch"] = {"kind": type(backend).__name__,
                          "health": asdict(backend.health()),
                          "stats": asdict(backend.stats())}
    return entry or None
