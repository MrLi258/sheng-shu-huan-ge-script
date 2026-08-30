# 数据模型：动态任务运行时、定时调度与弹窗抢占

## ReaderSpec

- `id`：任务内 kebab-case 唯一标识。
- `type`：`ocr-regex` 或 `ocr-duration`。
- `region`：720×1280 内像素区域。
- `pattern`：必须可编译，命名组不得重复。
- `required_groups`：必须存在于正则命名组。
- `confidence`：0..1。
- `preprocess`：放大、灰度、阈值化和反色选项。

## ReaderResult

- `success`、`raw_text`、`normalized_text`、`confidence`。
- `values: dict[str, int]`。
- `region`、`error`。
- 成功结果必含所有 required groups；失败结果不得带可供执行器使用的变量。

## RuntimeVariables

- 当前任务作用域的 `dict[str, int]`。
- 读取节点只有在 Reader 成功后原子合并变量。
- 条件引用不存在变量时返回条件错误，而不是 `0`。

## WorkflowNode

- 公共字段：`id`、`type`。
- `ActionNode`：现有前置页面、动作、后置页面、等待、验证、重试。
- `ReadNode`：预期页面、reader、变量前缀和重试。
- `IfNode`：条件、then 节点、else 节点。
- `ProgressLoopNode`：reader、remaining/total 变量、body、最大循环、最大停滞。
- `CompleteNode`：终止当前任务并返回成功。
- 所有节点 ID 在整个任务树内唯一，最大嵌套深度 8。

## Condition

- `PageCondition(page_id)`。
- `IntegerCondition(variable, op, value)`，op 为 `eq/ne/gt/gte/lt/lte`。
- `AllCondition`、`AnyCondition`、`NotCondition`。
- 空的 all/any、未知 Page ID、未知变量和非法操作符均为清单错误或运行错误。

## TaskProgress

- `target`、`completed`、`remaining`、`iterations`、`stalled_iterations`。
- 状态：`unknown → ready|waiting|completed|failed|preempted`。
- 有 total 和 remaining 时：`completed = total - remaining`。
- 新 remaining 大于 total、为负或超过上限时拒绝更新。

## RuntimeTaskState

- `task_id`、`kind`（routine/scheduled）、`priority`。
- `status`、`next_eligible_at`、`progress`、`last_error`、`last_reader_text`。
- 仅存在于当前进程；通过不可变快照向观察者发布。

## TaskProbeDefinition

- `steps`：从主页进入可用性页面并读取游戏状态的显式节点树。
- `duration_variable`：大于零时计算 `next_eligible_at`，等于零时为 ready。
- `completed_when`：受限页面/整数条件，命中后为 completed，优先于倒计时。
- 探测前后都必须通过主页恢复管理器确认主页；失败时返回 failed 并采用 `probe_retry_seconds`。

## ScheduleWindow

- `id`、`task_id`、`start`、`end`、`priority`、可选 weekdays。
- start 必须早于 end；首版不支持跨午夜窗口，跨午夜须拆成两个窗口。
- 状态：`pending → eligible → running → completed|expired|failed`。

## InterruptRequest

- `id`、`source`（popup/schedule）、`priority`、`created_at`、`evidence`。
- 排序：优先级降序、同级按截止时间升序、再按创建时间升序。
- 弹窗优先级区间高于所有定时和普通任务。

## PopupDefinition

- `id`、检测锚点、优先级、处理动作、禁区、阈值、轮询间隔、验证超时和最大处理次数。
- 状态：`idle → detected → queued → handling → cleared|failed`。
- 同一规则在 handling 时不能再次入队。

## HomeRecoveryDefinition

- 全局主页锚点、识别阈值、等待超时和应用重启超时。
- `routes` 将已知 Page ID 映射到一个经过模板定位与后置验证的恢复动作。
- 未知页面不选择 route，直接进入允许的应用重启恢复。

## RuntimeStateSnapshot

- 当前任务、待处理中断、所有任务状态、最近事件和停止原因。
- 快照不包含截图二进制、账号信息或敏感数据。
