# task.yaml 扩展契约

## 版本规则

- `schema_version: 1` 保持不变，但步骤节点必须显式声明 `type`；不兼容省略 `type` 的旧步骤。
- `steps` 中任何条目缺少 `type` 都视为清单错误。
- 现有 `pages`、`actions`、`already_done_pages` 和禁区语义不变。

## Reader

```yaml
readers:
  challenge-count:
    type: ocr-regex
    region: {x: 400, y: 220, width: 260, height: 60}
    pattern: '剩余次数[:：]\s*(?P<remaining>\d+)\s*/\s*(?P<total>\d+)'
    required_groups: [remaining, total]
    confidence: 0.80
    preprocess: {scale: 2, grayscale: true, threshold: otsu, invert: false}
```

## 节点

```yaml
steps:
  - id: read-count
    type: read
    pre_page: challenge-page
    reader: challenge-count
    max_retries: 2

  - id: choose-path
    type: if
    condition:
      any:
        - {page: challenge-done}
        - {variable: remaining, op: eq, value: 0}
    then:
      - {id: finish, type: complete}
    else:
      - id: challenge-loop
        type: progress-loop
        reader: challenge-count
        remaining_variable: remaining
        total_variable: total
        max_iterations: 20
        max_stalled_iterations: 2
        body:
          - {id: start, type: action, pre_page: challenge-page, action: start, post_page: result}
          - {id: close, type: action, pre_page: result, action: close, post_page: challenge-page}
```

## 可用性探测

任务可选 `probe`。调度器从主页执行这组节点，随后仅依据受限完成条件和倒计时变量返回 `completed`、`waiting` 或 `ready`；探测结束后必须恢复主页。

```yaml
probe:
  steps:
    - {id: probe-enter, type: action, pre_page: home, action: enter-challenge, post_page: challenge-page}
    - {id: probe-cooldown, type: read, pre_page: challenge-page, reader: cooldown}
  duration_variable: duration_seconds
  completed_when:
    any:
      - {page: challenge-done}
      - {variable: remaining, op: eq, value: 0}
```

`probe` 节点 ID 与正式 `steps` 共享全任务唯一性约束。没有 `probe` 的普通任务视为随时可执行。

## 验证约束

- 所有节点 ID 全树唯一；嵌套深度最多 8。
- reader、page、action 引用必须存在。
- progress-loop 的上限均为正数，body 不得为空。
- 条件树每个节点只能出现一种条件类型。
- complete 没有子节点；命中后立即结束任务。
- 读取节点只在 pre_page 位于当前页面命中集合时执行。

## 主页恢复清单

```yaml
schema_version: 1
task: system-home
home_page: home
wait_timeout_seconds: 10
restart_timeout_seconds: 90
max_recovery_actions: 5
routes:
  - {page: challenge-page, action: close-challenge}
```

`task` 指向 `assets/tasks/<task>/task.yaml`，主页锚点、已知 Page ID 和 route 动作都由该任务级素材库提供。route 只能引用已登记页面和模板动作；未知页面不得选择默认点击或默认返回动作。
