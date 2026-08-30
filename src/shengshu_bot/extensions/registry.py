from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Mapping

import numpy as np

@dataclass(frozen=True)
class VisionFunctionContext:
    screen: np.ndarray
    screen_revision: int
    task_root: Path
    variables: Mapping[str, Any]
    diagnostic_directory: Path


@dataclass(frozen=True)
class VisionFunctionResult:
    success: bool
    outputs: Mapping[str, Any] = field(default_factory=dict)
    message: str = ""

    @classmethod
    def ok(cls, **outputs: Any) -> "VisionFunctionResult": return cls(True, outputs)
    @classmethod
    def failed(cls, message: str) -> "VisionFunctionResult": return cls(False, {}, message)


@dataclass(frozen=True)
class _Registration:
    task: str
    name: str
    outputs: Mapping[str, str]
    function: Callable[[VisionFunctionContext, Mapping[str, Any]], VisionFunctionResult]


_REGISTRATIONS: dict[tuple[str, str], _Registration] = {}


def register_vision_function(*, task: str, name: str, outputs: Mapping[str, str]):
    def decorate(function):
        key = (task, name)
        if key in _REGISTRATIONS: raise ValueError(f"视觉函数重复注册: {task}/{name}")
        allowed = {"string", "integer", "float", "boolean", "point", "rectangle", "match", "match-list"}
        normalized = {key: str(value) for key, value in outputs.items()}
        unknown = set(normalized.values()) - allowed
        if unknown: raise ValueError("视觉函数输出类型无效: " + ", ".join(sorted(unknown)))
        _REGISTRATIONS[key] = _Registration(task, name, MappingProxyType(normalized), function)
        return function
    return decorate


class VisionFunctionRegistry:
    def __init__(self, discover: bool = True):
        if discover:
            import shengshu_bot.extensions.tasks as package
            for module in pkgutil.iter_modules(package.__path__, package.__name__ + "."):
                importlib.import_module(module.name)

    def get(self, task: str, name: str) -> _Registration:
        try: return _REGISTRATIONS[(task, name)]
        except KeyError as exc: raise KeyError(f"任务 {task} 未注册视觉函数: {name}") from exc

    def list(self, task: str | None = None) -> tuple[dict[str, Any], ...]:
        return tuple({"task": item.task, "name": item.name, "outputs": dict(item.outputs)}
                     for item in _REGISTRATIONS.values() if task is None or item.task == task)

    def call(self, task: str, name: str, context: VisionFunctionContext, inputs: Mapping[str, Any]) -> VisionFunctionResult:
        return self.get(task, name).function(context, MappingProxyType(dict(inputs)))

