# 运行时接口契约

```python
class Reader(Protocol):
    def read(self, screen: NDArray, spec: ReaderSpec) -> ReaderResult: ...

class ReaderRegistry:
    def register(self, reader_type: str, factory: ReaderFactory) -> None: ...
    def create(self, spec: ReaderSpec) -> Reader: ...

class PreemptionToken:
    def request(self, reason: str, priority: int) -> None: ...
    def checkpoint(self) -> None: ...  # 被抢占时抛出受控异常

class RuntimeStateStore:
    def update(self, task_id: str, **changes) -> None: ...
    def snapshot(self) -> RuntimeStateSnapshot: ...
    def subscribe(self, listener: StateListener) -> Unsubscribe: ...

class RuntimeArbiter:
    def submit(self, request: InterruptRequest) -> None: ...
    def next_request(self) -> InterruptRequest | None: ...

class WorkflowExecutor:
    def run(self, task: TaskDefinition, context: TaskContext) -> TaskResult: ...

class TaskRunner:
    def run_from_home(self, task: TaskDefinition, context: TaskContext) -> TaskResult: ...

class Scheduler:
    def run_forever(self) -> None: ...
    def stop(self) -> None: ...
```

## 中断检查点

- 截图完成后。
- 动作定位前和确认后。
- 设备动作完成后。
- 后置页面轮询每一轮。
- read、if 和 progress-loop 边界。

一次设备命令开始后不响应抢占；下一检查点必须废弃此前的截图和坐标。

## 优先级

```text
popup > scheduled > routine
```

弹窗检测线程只能调用截图和 `RuntimeArbiter.submit`；处理动作由调度器所在的唯一执行线程调用。

弹窗启用集合按以下规则计算：profile 的 `enabled_interrupts` 是全局白名单；活动任务条目存在 `interrupts` 时取两者交集，不存在时使用全局白名单。未启用模板即使命中也只能写诊断事件。

## 结果

- `TaskStatus` 增加 `preempted`。
- 时间窗到期以 `preempted` 返回，并在 message 中使用 `schedule-window-expired` 原因。
- 弹窗成功不结束主任务；主步骤重新验证。
- 主页恢复失败覆盖原任务成功状态并返回 failed。
