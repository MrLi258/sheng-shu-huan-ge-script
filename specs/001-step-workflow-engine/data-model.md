# Data Model: Task-Level Step Workflow Engine

## Static definitions

### TaskDefinition

| Field | Type | Validation |
|---|---|---|
| `id` | string | Unique kebab-case task slug. |
| `name` | string | Non-empty display name. |
| `screen` | `ScreenSpec` | Exactly 720×1280 in v1. |
| `pages` | map of `PageDefinition` | Non-empty, task-local unique keys. |
| `actions` | map of `ActionDefinition` | Task-local unique keys. |
| `steps` | ordered `StepDefinition[]` | Non-empty, unique step IDs. |
| `already_done_pages` | page ID list | Optional; all IDs must exist. |
| `forbidden_regions` | `Region[]` | Optional; all fit within the screen. |

### PageDefinition

- `id`: key in the task's `pages` map.
- `anchors`: one or more `TemplateReference` values; v1 requires all anchors to match.

### TemplateReference

- `file`: relative path that exists within the task root.
- `region`: optional search region; full screen by default.
- `threshold`: inclusive float from 0 through 1.
- `offset`: action-only pixel offset added to the matched center.

### ActionDefinition

- `id`: key in the task's `actions` map.
- `type`: `click` or `swipe`.
- `target`: one `TemplateReference`, normally in `actions/`.
- `swipe`: required only for swipe; contains `delta_x`, `delta_y`, and positive `duration_ms`.

### StepDefinition

| Field | Validation |
|---|---|
| `id` | Unique in task. |
| `pre_page` | Existing page ID. |
| `action` | Existing action ID. |
| `post_page` | Existing page ID. |
| `settle_seconds` | Non-negative. |
| `verify_timeout_seconds` | Positive. |
| `verify_interval_seconds` | Positive and not greater than timeout. |
| `max_retries` | Non-negative integer; total attempts are `1 + max_retries`. |

### Value objects

- `Region(x, y, width, height)`: non-negative origin, positive size, entirely on screen.
- `Point(x, y)`: integer pixel coordinate or offset.
- `ScreenSpec(width, height)`: 720×1280 for this release.
- `SwipeSpec(delta_x, delta_y, duration_ms)`: end equals matched start plus delta.

## Runtime entities

### PageObservation

- `status`: `matched` or `unknown`.
- `matched_page_ids`: 当前画面满足的全部任务级 Page ID；允许父页面和内嵌页面同时存在。
- `matches`: anchor-level `MatchResult` evidence.
- `matches_page(page_id)`: 判断预期页面是否包含在命中集合中。
- capture timestamp/context for logs.

### StepRuntimeState

- `step_id`.
- `status`: `pending`, `running`, `success`, `failed`, or `cancelled`.
- ordered `AttemptRecord[]`.
- start and finish timestamps.

Valid terminal transitions are `pending -> running -> success|failed|cancelled`. A failed attempt leaves the step running while retries remain. Only `success` unlocks the next step.

### AttemptRecord

- One-based attempt number.
- Stage: `precondition`, `locate_action`, `safety`, `confirmation`, `perform_action`, or `postcondition`.
- Outcome: `success`, `retryable_failure`, `cancelled`, `dry_run`, or `terminal_failure`.
- Expected/observed page, match confidence, resolved coordinates, reason, and optional screenshot path.

### TaskResult mapping

- `SUCCESS`: all ordered steps succeeded.
- `ALREADY_DONE`: initial page matched an already-done page.
- `DRY_RUN`: the next action was located and safety-validated but not performed.
- `CANCELLED`: confirmation was declined.
- `TIMEOUT`: expected post-page did not appear within policy after retries.
- `FAILED`: validation, ambiguity, device, screenshot, matching, action, or safety failure terminated execution.

## Relationships and loader validation

```text
TaskDefinition
├── steps[*].pre_page ───────> pages[id]
├── steps[*].post_page ──────> pages[id]
├── steps[*].action ─────────> actions[id]
└── already_done_pages[*] ───> pages[id]
```

Before any device action, the loader reports all duplicate IDs, missing references/files, invalid thresholds/timing, out-of-screen regions, mismatched action fields, absolute paths, and task-root traversal.
