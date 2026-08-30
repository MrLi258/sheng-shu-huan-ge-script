# 运行调试协议（Spec 04）

## 传输与恢复

- WebSocket：`/api/v1/events?token=<会话令牌>`，校验相同本机 Origin。
- 事件包含 `sequence/type/timestamp/payload`；慢客户端队列有界，序号有缺口时通过 GET `/runs/{id}` 获取 snapshot。
- snapshot 包含 latest、call_stack、nodes。最近截图在 latest.screenshot.image，变量在 node-before/node-after.variables。
- 同一设备只允许一个运行作业。事件序号属于该工作台进程，不是磁盘持久化游标。

## 实际事件类型

`run-started`、`run-finished`、`node-before`、`node-after`、`node-failed`、`node-skipped`、`paused`、
`workflow-enter`、`workflow-exit`、`screenshot`、`matches`、`ocr`、`action-proposed`、
`loop-progress`、`wait-progress`、`confirmation-required`、`popup-started`、`popup-finished`。

## 命令

POST `/runs/{id}/{command}`：continue、step、stop、breakpoints、confirm。

```json
{"confirmation_id":"本次请求ID","accepted":true}
```

场景歧义时 confirmation-required 带 choices；确认时增加 `"choice":0`，从0开始。choice=0不是拒绝。
breakpoints 命令传 `{"breakpoints":["node-a","node-b"]}`。空列表清除断点。

## 安全

- 暂停和 confirm 后旧视觉坐标失效。模板重新匹配；视觉函数 point 重新执行生成函数，无可重算来源则失败。
- action-proposed 提供点击点、模板框、禁区，或滑动起终点；这只是预览，不是可复用动作授权。
- execute 启动请求必须同时传 task、execute_unlock（与task一致）、execute_serial（与当前serial一致）。
- 浏览器控件在启动后清空授权输入，刷新不会保留；工作台不存储长期 execute 授权。
- confirm 默认120秒超时，超时或拒绝不点击。取消状态不会再触发任务后置恢复点击。
- WebSocket断开请求停止交互运行并取消待确认动作；已发出的单次ADB操作可能完成，下一个安全检查点停止。
- daemon 使用独立的确认接口 `/daemon/confirm`，同样支持 choices 与确认超时。
