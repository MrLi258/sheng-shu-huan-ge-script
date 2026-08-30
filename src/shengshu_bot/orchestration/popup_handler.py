from __future__ import annotations

from pathlib import Path

from ..runtime import TaskContext, TaskResult, TaskStatus
from ..workflow import TaskDefinitionLoader, WorkflowExecutor
from .interrupts import PopupDefinition


class PopupHandler:
    def __init__(self, definitions: dict[str, PopupDefinition], tasks_root: Path):
        self.definitions = definitions
        self.tasks_root = tasks_root
        self.loader = TaskDefinitionLoader()
        self._handling: set[str] = set()

    def handle(self, popup_id: str, context: TaskContext) -> TaskResult:
        definition = self.definitions.get(popup_id)
        if definition is None:
            return TaskResult(TaskStatus.FAILED, f"未知弹窗: {popup_id}")
        if popup_id in self._handling:
            return TaskResult(TaskStatus.FAILED, f"拒绝递归处理弹窗: {popup_id}")
        self._handling.add(popup_id)
        try:
            task = self.loader.load(self.tasks_root / definition.task)
            return WorkflowExecutor().run(task, context, definition.workflow)
        finally:
            self._handling.discard(popup_id)
