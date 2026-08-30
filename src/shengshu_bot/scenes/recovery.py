from __future__ import annotations

from typing import Callable

from ..runtime import RunMode, TaskContext
from .loader import SceneDefinition
from .recognizer import SceneRecognizer


class SceneRecoveryManager:
    def __init__(self, recognizer: SceneRecognizer, run_workflow: Callable[[SceneDefinition, str], bool], home_scene: str = "scene.home", max_attempts: int = 3):
        self.recognizer, self.run_workflow, self.home_scene, self.max_attempts = recognizer, run_workflow, home_scene, max_attempts

    def ensure_home(self, context: TaskContext) -> bool:
        for _ in range(self.max_attempts):
            screen = context.screenshot(); observed = self.recognizer.recognize(screen, context.failure_directory)
            if observed.primary == self.home_scene: return True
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
            workflow = scene.return_workflow
            if not workflow or scene.route_task is None or workflow not in scene.route_task.workflows:
                return False
            if not self.run_workflow(scene, workflow): return False
        return False
