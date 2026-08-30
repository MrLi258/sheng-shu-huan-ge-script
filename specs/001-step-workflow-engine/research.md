# Research: Task-Level Step Workflow Engine

## Declarative tasks and a generic executor

**Decision**: Store pages, actions, ordered steps, retry policy, and already-done pages in task-local YAML and run them through one engine.

**Rationale**: Task differences are data; device, recognition, safety, and retry semantics must stay consistent.

**Alternatives considered**: A Python state machine per task duplicates safeguards. A graph engine supports branching but exceeds the ordered-step scope. Coordinate macros violate visual verification.

## Task-local Page IDs

**Decision**: Use validated page ID strings scoped to each task rather than expanding the global `PageState` enum.

**Rationale**: New tasks and pages should not require core-code changes or compete with other tasks.

**Alternatives considered**: A global enum gives autocomplete but couples all tasks. Inferring pages from buttons conflates page evidence with actions.

## Separate page anchors and action templates

**Decision**: `pages/` images identify a page; `actions/` images locate interactive targets. A page matches when all its anchors meet threshold.

**Rationale**: 稳定页面证据与瞬时动作目标具有不同生命周期。游戏界面普遍存在父模块与内嵌模块的包含关系，因此识别器保留全部命中 Page ID；零命中为 `UNKNOWN`，步骤按预期 Page ID 的集合成员关系验证。

**Alternatives considered**: 复用按钮作为页面标记会削弱后置条件证据；仅选择最高置信度会错误丢弃合法的父子页面关系；把多命中视为歧义则无法表达包含式界面。

## Fresh full-step retries

**Decision**: `max_retries` means retries after the first attempt. Every attempt starts with a new screenshot and repeats pre-page recognition and action localization. Postcondition checks poll new screenshots.

**Rationale**: After delay, animation, or failure, cached pages and coordinates can be stale.

**Alternatives considered**: Re-clicking cached coordinates is unsafe. Fixed sleep chains cannot distinguish slow success from failure.

## Settle delay plus condition polling

**Decision**: After acting, wait `settle_seconds`, then poll every `verify_interval_seconds` until `verify_timeout_seconds`, using an injectable monotonic clock.

**Rationale**: The settle delay allows animation to begin, but the recognized page remains the only success criterion. Clock injection keeps tests deterministic.

**Alternatives considered**: Delay-only success violates the constitution. Immediate polling creates needless screenshots during known animation startup.

## Unified safe action execution

**Decision**: Click and swipe use one executor in every mode. Click points and swipe endpoints must be in bounds; a swipe segment may not intersect a forbidden region. `execute` suppresses confirmation, never safety.

**Rationale**: Central enforcement prevents individual tasks from bypassing paid-area protections.

**Alternatives considered**: Task-local safety is easy to omit. Confirm-only safety leaves unattended execution exposed.

## Already-done guard

**Decision**: A task may declare `already_done_pages`; a unique initial match returns `ALREADY_DONE` before steps run.

**Rationale**: This preserves the public result without pretending skipped steps succeeded or introducing graph branching.

**Alternatives considered**: Returning generic success loses information. A synthetic no-op step weakens the all-steps-success invariant.

## Task asset confinement

**Decision**: Store `task.yaml`, `pages/`, and `actions/` below `assets/tasks/<task-id>/`. Paths are relative, normalized, and must remain inside that root.

**Rationale**: Tasks become portable and independently testable; confinement prevents path traversal and cross-task template use.

**Alternatives considered**: A global directory causes naming collisions and accidental cross-task matches. Embedded image data is difficult to collect and review.

## Compatibility through adapters

**Decision**: Preserve `AndroidDevice`, `VisionEngine.match`, `Task.run(context) -> TaskResult`, status values, and `run daily-signin`; migrate daily sign-in behind a thin adapter.

**Rationale**: Existing device, CLI, and safety tests remain useful while the orchestration internals improve.

**Alternatives considered**: Replacing all public interfaces increases migration risk without improving this feature.
