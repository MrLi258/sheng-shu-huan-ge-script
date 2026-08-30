# Workflow Engine Contract

## Python boundaries

```python
class TaskDefinitionLoader:
    def load(self, task_root: Path) -> TaskDefinition: ...

class PageRecognizer:
    def recognize(self, screen: NDArray, task: TaskDefinition) -> PageObservation: ...

class WorkflowExecutor:
    def run(self, task: TaskDefinition, context: TaskContext) -> TaskResult: ...
```

Workflow code may operate a device only through `AndroidDevice` and match images only through `VisionEngine.match(screen, template_spec)`. The existing adapter contract remains `Task.run(context) -> TaskResult`.

## Recognition

- Consider only anchors owned by the active task.
- Match every anchor within its own region and threshold.
- A page qualifies only when all required anchors match.
- 一个或多个页面成立时返回 `matched` 及完整 Page ID 集合；零命中返回 `unknown`。
- 前置或后置验证只检查预期 Page ID 是否位于命中集合，不因父页面与内嵌页面同时成立而失败。
- `unknown` 不允许执行动作。
- Page anchors never become action targets implicitly.
- Every newly captured frame must be 720×1280; a mismatch is a terminal failure even if an earlier frame had the correct size.

## Ordered execution

- Execute steps in manifest order.
- Every step has one pre-page, one action, and one post-page.
- `max_retries: N` permits at most `N + 1` complete attempts.
- Every attempt begins with a new screenshot and new target localization.
- Perform at most one device action per attempt.
- Poll the post-page from new screenshots until match or timeout.
- Only post-page success marks a step successful and unlocks the next step.
- Only all-successful steps produce task `SUCCESS`.

## 错误与重试分类

- 在仍有额度时可重试：预期前置页面不在命中集合、页面未知、动作模板低置信度、单次截图失败、后置验证超时。
- 立即终止且不重试：设备断线、分辨率不符、安全禁区拒绝、用户取消确认、设备动作调用异常、任务清单校验失败。
- 每次重试必须重新截图、重新识别前置页面并重新定位动作，不得复用任何旧坐标。
- 后置页面超时且用尽额度返回 `TIMEOUT`；其他重试耗尽或终止错误返回 `FAILED`，确认拒绝返回 `CANCELLED`。

## Run modes

- `dry-run`: validate pre-page, target, and safety; return `DRY_RUN` before device input.
- `confirm`: ask immediately before each action; rejection returns `CANCELLED` immediately.
- `execute`: act without confirmation.
- Bounds and forbidden regions apply identically in every mode.

## Safety

- Click coordinate equals match center plus offset and must be in bounds and outside all forbidden regions.
- Swipe start equals match center plus offset; start/end must be in bounds and its segment must not intersect a forbidden region.
- A rejection is terminal and never falls back to a fixed coordinate.

## Failure evidence

Terminal failures identify task, step, attempt, stage, expected page, observed recognition status, and reason. If a valid frame exists, save it using the current failure-artifact convention and log its path without secrets.

## CLI

```text
uv run shengshu-bot run <task-id> [--mode dry-run|confirm|execute] [--serial SERIAL]
```

`daily-signin` remains valid. Existing status-to-exit-code behavior remains stable. Invalid manifests fail before device input and identify the invalid field/path.

The daily-signin adapter loads local `assets/tasks/daily-signin/task.yaml`. The repository contains only `task.example.yaml`; when the local manifest or referenced images are absent, the CLI exits before device input and explains how to copy/configure the example and capture the missing assets.

An `already_done_pages` pre-check returns `ALREADY_DONE` only when exactly one configured completion page matches. Multiple matching pages return an ambiguity failure.
