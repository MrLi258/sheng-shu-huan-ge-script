# Implementation Plan: Task-Level Step Workflow Engine

**Branch**: `001-step-workflow-engine` | **Date**: 2026-08-28 | **Spec**: [spec.md](./spec.md)

**Input**: Feature specification from `specs/001-step-workflow-engine/spec.md`

## Summary

Replace the daily-signin-specific control loop with a generic declarative workflow engine. A task owns its page anchors, action templates, ordered steps, retry policy, and optional already-done pages. Every attempt obtains fresh screenshots, uniquely verifies the expected task-local page, freshly locates the allowed action, applies run-mode and forbidden-region safety, performs click or swipe, and polls for the expected post-action page. A task succeeds only when every ordered step succeeds.

## Technical Context

**Language/Version**: Python 3.12  
**Primary Dependencies**: OpenCV, NumPy, PyYAML, existing ADB adapter, Python standard library  
**Storage**: Filesystem YAML manifests and PNG templates; runtime state remains in memory  
**Testing**: pytest, `FakeDevice`, synthetic images, scripted screenshots, injectable fake clock  
**Target Platform**: Windows controlling a 720×1280 Android emulator/cloud phone through ADB  
**Project Type**: Single Python CLI package  
**Performance Goals**: Page recognition or one action lookup within 1 second on the development baseline for tasks with at most 50 templates; never scan another task's templates  
**Constraints**: No OCR or coordinate-only fallback; no action when the expected page is absent; explicit ADB serial; execute cannot bypass forbidden regions; no real game screenshots committed  
**Scale/Scope**: One device/account per process; dozens of tasks, normally ≤20 steps, ≤10 pages, and ≤50 templates per task

## Constitution Check

*GATE: Passed before research and re-checked after design.*

| Principle | Status | Design response |
|---|---|---|
| Visual confirmation before action | PASS | Every attempt uses fresh precondition, target, and postcondition evidence; time alone never means success. |
| Safety boundaries are non-bypassable | PASS | One executor applies mode, bounds, and forbidden-region checks to click and swipe. |
| Device/business separation | PASS | Workflow code depends on `AndroidDevice`, `VisionEngine`, and `TaskResult`, never subprocess. |
| Layered tests are a merge gate | PASS | Unit, integration, contract, CLI, and real-device validation are specified. |
| Failures are diagnosable | PASS | Attempt records identify stage/reason and terminal failures retain screenshots and structured logs. |

**Post-design re-check**: PASS. The data model and contracts preserve all principles; no exception is required.

## Project Structure

### Documentation (this feature)

```text
specs/001-step-workflow-engine/
├── spec.md
├── plan.md
├── research.md
├── data-model.md
├── quickstart.md
├── contracts/
│   ├── task-definition.schema.yaml
│   └── workflow-engine.md
└── checklists/requirements.md
```

### Source Code (repository root)

```text
src/shengshu_bot/
├── cli.py
├── collector.py
├── device.py
├── models.py
├── vision.py
├── workflow/
│   ├── __init__.py
│   ├── actions.py
│   ├── clock.py
│   ├── executor.py
│   ├── loader.py
│   ├── models.py
│   └── recognizer.py
└── tasks/daily_signin.py

assets/tasks/<task-id>/
├── task.yaml
├── pages/*.png
└── actions/*.png

tests/
├── contract/
├── integration/
├── unit/
└── cli/
```

**Structure Decision**: Keep the existing single-package layout and add one cohesive `workflow` subpackage. Each task owns one asset root. `daily_signin.py` becomes a thin adapter loading `assets/tasks/daily-signin/task.yaml`, preserving `uv run shengshu-bot run daily-signin` and existing `TaskResult` statuses.

## Design

### Responsibilities

- `workflow.models`: immutable definitions and runtime records. Page IDs are task-local validated strings, not additions to the global `PageState` enum.
- `workflow.loader`: parse YAML, collect validation errors, resolve paths relative to the task root, and reject absolute paths or `..` traversal.
- `workflow.recognizer`: 只匹配当前任务页面锚点，返回全部成立的 Page ID；零命中为 `UNKNOWN`，允许父页面与内嵌页面同时命中。
- `workflow.actions`: locate one referenced target, compute coordinates, enforce modes and forbidden regions, then call only `AndroidDevice`.
- `workflow.executor`: execute ordered steps, own retry/timeout behavior, record attempts, capture failures, and map outcomes to `TaskResult`.
- `workflow.clock`: injectable monotonic clock and sleeper so timeout tests incur no real delay.

### Attempt algorithm

For every step, total attempts equal `1 + max_retries`:

1. 截取新画面，并要求 `pre_page` 位于该画面的 Page ID 命中集合中。
2. Match the step action on that screenshot and require its threshold.
3. Resolve coordinates and apply all safety rules and the selected run mode.
4. `dry-run` returns `DRY_RUN` before acting; confirmation rejection returns `CANCELLED` without retry.
5. Execute click/swipe, wait `settle_seconds`, then poll fresh screenshots every `verify_interval_seconds`.
6. 在 `verify_timeout_seconds` 内，只要 `post_page` 出现在新截图的命中集合中就标记成功。
7. 当前置 Page ID 不在命中集合、页面未知、动作目标置信度不足、截图失败或后置验证超时时，记录尝试并在额度内从步骤 1 重试；不得复用截图或坐标。

任务开始时检查可选 `already_done_pages`，只要它与页面命中集合存在交集就返回 `ALREADY_DONE`。设备断线、分辨率不符、安全拒绝、用户取消和设备动作异常立即终止。每张新截图都校验为 720×1280。后置条件耗尽返回 `TIMEOUT`，其他耗尽失败返回 `FAILED`。

### Compatibility and migration

- Preserve `AndroidDevice`, `VisionEngine.match`, `Task.run(context)`, `TaskResult`, run modes, statuses, and CLI exit-code behavior.
- Add task-scoped vision loading; the new executor never scans the legacy global template registry.
- Add task, role (`page-anchor`/`action-target`), and logical-name inputs to the visual collector. Retain legacy capture/recognize temporarily and document it as compatibility-only.
- Migrate daily sign-in to an adapter that loads local `assets/tasks/daily-signin/task.yaml`. Commit only `task.example.yaml`; when the local manifest or captured assets are absent, fail before device input with instructions to copy the example and collect templates.
- Extend `FakeDevice` or fixtures to advance screenshots after actions; do not weaken the production device interface.

## Verification Strategy

- Unit: models/load validation, references/path traversal, task isolation, unknown/multiple matching pages, thresholds/offsets, click/swipe safety geometry, retry counts, and fake clock.
- Integration: normal multi-step run, already done, bad precondition, delayed popup, timeout/retry, exhaustion, screenshot failure, disconnect, cancellation, and dry-run.
- Contract: validate manifests against the schema and verify all assets remain within their task root.
- CLI: generic `run <task-id>`, preserved `daily-signin`, task-aware capture/recognize, exit codes, and validation messages.
- Real device: follow `quickstart.md` in confirm mode on a 720×1280 LDPlayer instance and inspect failure evidence.

## Complexity Tracking

No constitution violations or exceptional complexity are introduced.
