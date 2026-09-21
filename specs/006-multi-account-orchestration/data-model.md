# Data Model

## AccountFieldDefinition

- `key`: 创建后不可改名的字段键。
- `label`: 可修改的显示名称。
- `type`: `string|integer|float|boolean`。
- `secret`: 是否本机加密且只返回设置状态。
- `unique`: 是否要求全部账号的非空值唯一。

## Account

- `id`: 本地稳定 ID，供 UI 和绑定关系使用。
- `name`: 显示名称。
- `fields`: 按共享字段模板保存的非敏感值。
- `secret_fields`: 按字段键保存的本机加密值。
- `enabled`, `order`: 是否参与调度及号池顺序。

密码只允许在受控写入和运行时注入路径出现，所有序列化、事件和错误输出必须脱敏。

## Plan

- `id`, `name`, `scope`（global/account）、`source_id`、`profile`、`fixed_rounds`。
- global plan 保存现有 automation profile；account plan 保存创建时的 profile 快照。

## AccountPlanBinding

- `account_id`, `plan_id`, `enabled`。
- 同一账号最多一个 enabled 绑定；复制操作生成新的 account plan。

## LifecycleGraph

- `schema_version`: 新建图为 `2`；v1 固定角色文档仅兼容读取。
- `nodes`: `workflow|identity-gate|plan|safe-exit|done|fail`，内部 `id` 和位置由编辑器维护。
- workflow 节点使用真实 `task_id + workflow_name` 联合定位，并从 interface 生成输入和输出配置。
- `inputs`: 参数到 `{account_field: key}`、`{literal: value}` 或省略/默认的映射。
- `routes`: 输出端口到内部节点 ID；boolean 使用 true/false，其他标量必须有明确值和 default。

## AccountRunState

- `account_id`, `plan_id`；敏感字段不进入状态快照。
- `phase`: `queued|lifecycle|running|logout|completed|failed|stopped`。
- `round`, `fixed_rounds`, `current_task`, `identity_status`, `current_node_id`, `error`, `updated_at`。
- `lifecycle_trace`: 最近有序节点/路由事件，统一递归脱敏。
- `tasks`: 以 `(account_id, plan_id, task_id)` 为键的现有 RuntimeTaskState 快照。

## State transitions

`queued → lifecycle → running → logout → completed → next account`。

任何未知页面、身份不匹配、恢复失败、凭据解密失败、设备断连或 logout 失败都转为 `failed/stopped`，不自动跳过。
