from __future__ import annotations

from datetime import datetime

from ..runtime import TaskContext, TaskResult, TaskStatus
from ..scenes import SceneRecoveryManager
from ..workflow import TaskDefinition, WorkflowExecutor


class TaskRunner:
    def __init__(self, context: TaskContext, *, recover_before: bool = True, recover_after: bool = True):
        self.context = context
        self.recover_before = recover_before
        self.recover_after = recover_after

    def run(self, task: TaskDefinition, deadline: datetime | None = None) -> TaskResult:
        executor = WorkflowExecutor()

        def run_route(scene, workflow: str) -> bool:
            result = executor.run(scene.route_task, self.context, workflow)
            return result.status in {TaskStatus.SUCCESS, TaskStatus.COMPLETED, TaskStatus.DRY_RUN}

        recovery = (
            SceneRecoveryManager(self.context.scene_matcher, run_route)
            if self.context.scene_matcher is not None
            else None
        )
        if recovery is not None and self.recover_before and not recovery.ensure_home(self.context):
            return TaskResult(TaskStatus.FAILED, "任务开始前无法根据场景路由恢复主页")
        result = executor.run(task, self.context, "main")
        if (
            recovery is not None
            and self.recover_after
            and result.status not in {TaskStatus.PREEMPTED,TaskStatus.CANCELLED}
            and not recovery.ensure_home(self.context)
        ):
            return TaskResult(TaskStatus.FAILED, f"{result.status.value} 后无法根据场景路由恢复主页")
        return result
