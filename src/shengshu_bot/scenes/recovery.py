from __future__ import annotations

from typing import Callable
import time
from datetime import datetime,timedelta

from ..runtime import RunMode, TaskContext
from .loader import SceneDefinition
from .recognizer import SceneRecognizer


class SceneRecoveryManager:
    def __init__(self, recognizer: SceneRecognizer, run_workflow: Callable[[SceneDefinition, str], bool], home_scene: str = "scene.home", max_attempts: int = 16, timeout_seconds: float = 180):
        self.recognizer, self.run_workflow, self.home_scene, self.max_attempts = recognizer, run_workflow, home_scene, max_attempts
        self.timeout_seconds=timeout_seconds

    def ensure_home(self, context: TaskContext) -> bool:
        deadline=time.monotonic()+self.timeout_seconds
        expected=None
        for attempt in range(self.max_attempts+1):
            context.preemption.checkpoint()
            if time.monotonic()>deadline:return False
            if context.execution_deadline is not None and datetime.now(context.execution_deadline.tzinfo)>=context.execution_deadline:return False
            context.frame['popup_stage']='scene-recovery'
            if context.interrupt_drain:
                try:context.interrupt_drain()
                except Exception:
                    context.automation_blocked=True
                    raise
            if time.monotonic()>deadline:return False
            if context.execution_deadline is not None and datetime.now(context.execution_deadline.tzinfo)>=context.execution_deadline:return False
            screen = context.screenshot(); observed = self.recognizer.recognize(screen, context.failure_directory)
            if context.event_sink:context.event_sink.publish('home-verification',scene=observed.primary,expected=expected or self.home_scene,attempt=attempt,verified=not observed.ambiguous and observed.primary==self.home_scene)
            if expected and (observed.ambiguous or observed.primary!=expected):return False
            if observed.primary == self.home_scene and not observed.ambiguous: return True
            if attempt==self.max_attempts:return False
            if not observed.candidates: return False
            selected = observed.candidates[0]
            if observed.ambiguous and context.mode == RunMode.DRY_RUN: return False
            if observed.ambiguous and context.mode == RunMode.CONFIRM:
                choices=observed.candidates[:3]
                if context.choose_scene is not None:
                    index=context.choose_scene([{"id":item.id,"score":item.score} for item in choices])
                else:
                    print("场景候选前三名:")
                    for i,item in enumerate(choices):print(f"{i}: {item.id} ({item.score:.4f})")
                    try:index=int(input("选择返回路线索引: ").strip())
                    except ValueError:return False
                if type(index) is not int or not 0<=index<len(choices):return False
                selected=choices[index]
            scene = self.recognizer.catalog.scenes[selected.id]
            if not scene.parent:return False
            if context.mode==RunMode.DRY_RUN:return False
            workflow = scene.return_workflow
            if not workflow or scene.route_task is None or workflow not in scene.route_task.workflows:
                return False
            previous_deadline=context.execution_deadline
            route_deadline=datetime.now().astimezone()+timedelta(seconds=max(0,deadline-time.monotonic()))
            context.execution_deadline=min(previous_deadline,route_deadline) if previous_deadline else route_deadline
            try:
                if not self.run_workflow(scene, workflow): return False
            finally:context.execution_deadline=previous_deadline
            expected=scene.parent
        return False
