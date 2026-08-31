from __future__ import annotations

from datetime import datetime
from dataclasses import replace

from ..runtime import TaskContext, TaskResult, TaskStatus,TaskCancelled,PreemptionRequested,RunMode
from ..scenes import SceneRecoveryManager
from ..workflow import TaskDefinition, WorkflowExecutor


class TaskRunner:
    def __init__(self, context: TaskContext, *, recover_before: bool = True, recover_after: bool = True):
        self.context = context
        self.recover_before = recover_before
        self.recover_after = recover_after

    def run(self, task: TaskDefinition, deadline: datetime | None = None, inputs=None) -> TaskResult:
        try:return self._run(task,deadline,inputs)
        except TaskCancelled as exc:return TaskResult(TaskStatus.CANCELLED,str(exc),home_verified=False)
        except PreemptionRequested as exc:return TaskResult(TaskStatus.PREEMPTED,str(exc),home_verified=False)

    def _run(self, task: TaskDefinition, deadline: datetime | None = None, inputs=None) -> TaskResult:
        from ..workflow.library import WorkflowLibrary
        from ..workflow.parameters import main_arguments
        main_arguments(task, inputs)
        if self.context.workflow_library is None:
            self.context.workflow_library = WorkflowLibrary(task.root.parent, {task.id: task})
        self.context.workflow_library.validate(task)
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
            if self.context.last_screen is not None:self.context.save_failure(self.context.last_screen,'home-before-unverified')
            return TaskResult(TaskStatus.DRY_RUN if self.context.mode==RunMode.DRY_RUN else TaskStatus.FAILED, "任务开始前未验证主页闭环，停止交接",home_verified=False)
        self.context.execution_deadline=deadline
        try:result = executor.run(task, self.context, "main", inputs)
        finally:self.context.execution_deadline=None
        if self.context.automation_blocked:return replace(result,home_verified=False)
        if (
            recovery is not None
            and self.recover_after
            and result.status not in {TaskStatus.PREEMPTED,TaskStatus.CANCELLED}
            and not recovery.ensure_home(self.context)
        ):
            if self.context.last_screen is not None:self.context.save_failure(self.context.last_screen,'home-after-unverified')
            return replace(result,status=TaskStatus.FAILED,message=f"{result.status.value} 后无法根据场景路由恢复主页",home_verified=False)
        return replace(result,home_verified=True if recovery and self.recover_after and result.status not in {TaskStatus.PREEMPTED,TaskStatus.CANCELLED} else None)
