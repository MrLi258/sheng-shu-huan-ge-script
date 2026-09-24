from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from ..runtime import TaskCancelled,PreemptionRequested,RunMode,TaskContext,TaskResult,TaskStatus
from ..scenes import SceneRecoveryManager
from ..workflow import TaskDefinition,WorkflowExecutor


class TaskRunner:
    def __init__(self,context:TaskContext,*,recover_before:bool=True,recover_after:bool=True,recovery_attempts:int=1):
        self.context=context;self.recover_before=recover_before;self.recover_after=recover_after;self.recovery_attempts=recovery_attempts

    def _recovery(self):
        if self.context.scene_matcher is None:return None
        executor=WorkflowExecutor()
        def route(scene,workflow):
            result=executor.run(scene.route_task,self.context,workflow)
            return result.status in {TaskStatus.SUCCESS,TaskStatus.COMPLETED,TaskStatus.DRY_RUN}
        return SceneRecoveryManager(self.context.scene_matcher,route)

    def _home(self,recovery,name):
        for _ in range(self.recovery_attempts):
            if recovery and recovery.ensure_home(self.context):return True
        if self.context.last_screen is not None:self.context.save_failure(self.context.last_screen,name)
        return False

    def run(self,task:TaskDefinition,deadline:datetime|None=None,inputs=None,variable_values=None,on_variable_set=None,*,recover_before:bool|None=None,recover_after:bool|None=None,recover_on_preempt:bool=True,recover_on_timeout:bool=True)->TaskResult:
        before=self.recover_before if recover_before is None else recover_before
        after=self.recover_after if recover_after is None else recover_after
        try:return self._run(task,deadline,inputs,variable_values,on_variable_set,before,after,recover_on_preempt,recover_on_timeout)
        except TaskCancelled as exc:return TaskResult(TaskStatus.CANCELLED,str(exc),home_verified=False)
        except PreemptionRequested as exc:
            if recover_on_preempt and exc.reason.startswith('scheduled:'):
                self.context.preemption.clear();ok=self._home(self._recovery(),'home-preempt-unverified')
                return TaskResult(TaskStatus.PREEMPTED,str(exc),home_verified=ok)
            return TaskResult(TaskStatus.PREEMPTED,str(exc),home_verified=False)
        except Exception as exc:
            if not self.context.automation_blocked:raise
            return TaskResult(TaskStatus.FAILED,str(exc),home_verified=False)

    def _run(self,task,deadline,inputs,variable_values,on_variable_set,before,after,on_preempt,on_timeout):
        from ..workflow.library import WorkflowLibrary
        from ..workflow.parameters import main_arguments
        main_arguments(task,inputs)
        if self.context.workflow_library is None:self.context.workflow_library=WorkflowLibrary(task.root.parent,{task.id:task})
        self.context.workflow_library.validate(task)
        recovery=self._recovery();self.context.execution_deadline=deadline;pushed_scoped: list[str] = []
        try:
            self.context.frame['popup_stage']='before-task'
            if self.context.interrupt_drain:self.context.interrupt_drain()
            if recovery is not None and before and not self._home(recovery,'home-before-unverified'):
                timed_out=deadline is not None and datetime.now(deadline.tzinfo)>=deadline
                return TaskResult(TaskStatus.TIMEOUT if timed_out else (TaskStatus.DRY_RUN if self.context.mode==RunMode.DRY_RUN else TaskStatus.FAILED),'任务开始前未验证主页闭环',home_verified=False)
            else:
                self.context.frame['popup_stage']='workflow'
                # 任务作用域局域弹窗仅在工作流执行窗口期加入检测合集（结束即 pop）
                if self.context.interrupt_push_scoped and task.expected_popups:
                    self.context.interrupt_push_scoped(task.expected_popups);pushed_scoped=list(task.expected_popups)
                result=WorkflowExecutor().run(task,self.context,'main',inputs,variable_values=variable_values,on_variable_set=on_variable_set)
            if self.context.automation_blocked:
                if result.status==TaskStatus.SKIPPED:return replace(result,status=TaskStatus.FAILED,message=result.message or 'Popup 或 Scene 恢复流程跳过，自动化状态不安全',home_verified=False)
                return replace(result,home_verified=False)
            if result.status==TaskStatus.PREEMPTED:
                if on_preempt:
                    self.context.preemption.clear();ok=self._home(recovery,'home-preempt-unverified')
                    return replace(result,home_verified=ok)
                return replace(result,home_verified=None)
            if result.status==TaskStatus.CANCELLED:return replace(result,home_verified=False)
            self.context.frame['popup_stage']='after-task'
            if self.context.interrupt_drain:self.context.interrupt_drain()
            if result.status!=TaskStatus.TIMEOUT and recovery is not None and after:
                if not self._home(recovery,'home-after-unverified'):
                    if deadline is not None and datetime.now(deadline.tzinfo)>=deadline:result=replace(result,status=TaskStatus.TIMEOUT,message='定时任务结束前未能返回主页')
                    else:
                        recovery_error=f'{result.status.value} 后无法根据场景路由恢复主页'
                        message=recovery_error if result.status in {TaskStatus.SUCCESS,TaskStatus.COMPLETED,TaskStatus.DRY_RUN} else f'{result.message}；{recovery_error}'
                        return replace(result,status=TaskStatus.FAILED,message=message,home_verified=False)
                else:return replace(result,home_verified=True)
            if result.status!=TaskStatus.TIMEOUT:return replace(result,home_verified=None)
        finally:
            self.context.execution_deadline=None
            if pushed_scoped and self.context.interrupt_pop_scoped:self.context.interrupt_pop_scoped(pushed_scoped)
        if on_timeout:
            ok=self._home(recovery,'home-timeout-unverified')
            return replace(result,home_verified=ok)
        return replace(result,home_verified=None)
