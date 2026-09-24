from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..geometry import PixelRegion, Point
from .values import VariableDefinition


@dataclass(frozen=True)
class TemplateDefinition:
    id: str
    file: Path
    threshold: float
    region: PixelRegion | None = None
    offset: Point = Point()


@dataclass(frozen=True)
class NodeDefinition:
    id: str
    type: str
    data: dict[str, Any] = field(default_factory=dict)
    children: dict[str, tuple["NodeDefinition", ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkflowDefinition:
    name: str
    steps: tuple[NodeDefinition, ...]
    interface: dict[str, Any] | None = None


@dataclass(frozen=True)
class TaskDefinition:
    id: str
    name: str
    width: int
    height: int
    variables: dict[str, VariableDefinition]
    templates: dict[str, TemplateDefinition]
    workflows: dict[str, WorkflowDefinition]
    forbidden_regions: tuple[PixelRegion, ...] = ()
    root: Path = Path(".")
    user_parameters: dict[str, Any] = field(default_factory=dict)
    completion_metric: dict[str, Any] | None = None
    # 任务作用域局域弹窗（task.yaml expected_popups，loader 解析为 PopupDefinition 映射）；
    # 任务开始时 push 进弹窗检测合集、任务结束 pop，不参与全局常驻检测
    expected_popups: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WorkflowReturn:
    status: str
    retry_after_seconds: float | None = None
    message: str = ""
    outputs: dict[str, Any] = field(default_factory=dict)
