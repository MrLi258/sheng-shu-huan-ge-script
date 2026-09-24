# Contract: 触控通道与设备装饰器（Touch Channel）

**Feature**: 008-low-latency-execution | **Date**: 2026-09-24
**Related**: [data-model.md](../data-model.md) | [research.md](../research.md)

本契约定义常驻触控后端、设备装饰器的接口边界、异常义务与指令格式。业务/工作流层只面向既有 `AndroidDevice` 接口，不感知本契约的内部细节。

---

## 1. TouchBackend 协议

```python
class TouchBackend(Protocol):
    def start(self) -> "TouchBackend": ...
    def tap(self, x: int, y: int) -> None: ...
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int = 500) -> None: ...
    def health(self) -> TouchHealth: ...
    def stats(self) -> TouchStats: ...
    def close(self, timeout: float = 5.0) -> None: ...
```

语义：
- 坐标入参为**屏幕像素坐标**（与 `AndroidDevice.tap` 一致），后端内部负责映射到触控面板坐标。
- `start()` 幂等；`close()` 必须释放 forward、终止设备端进程。
- 后端**只**表达标准触摸能力（按下/移动/抬起），不暴露按键注入、文本注入以外的任何系统能力。

## 2. 异常契约与调用方义务

| 异常 | 触发时机 | 含义 | 调用方义务 |
| --- | --- | --- | --- |
| `TouchUnavailable` | 写入**开始前**：未连接/重连中/握手或能力校验失败 | 本次**未注入** | 可安全回退 adb input（情形 B） |
| `TouchInjectionError` | 写入**中途**连接断开/写入不完整 | 是否送达**不确定** | **禁止重试、禁止回退**，直接上抛、保存现场（情形 C） |

- 后端不得吞掉连接错误后返回成功；也不得把情形 C 降级为 TouchUnavailable（那会诱发第二次注入）。

## 3. FastTouchDevice 行为真值表

`tap(x, y)` / `swipe(...)` 的判定：

| # | backend 状态 | 调用结果 | FastTouchDevice 行为 | 是否产生第二次注入 |
| --- | --- | --- | --- | --- |
| A | healthy | 写入完整返回 | 判定成功 | 否（仅 1 次） |
| B | 不可用 / 抛 TouchUnavailable（写入前） | 未注入 | 委托 `inner.tap/swipe`，记 fallback | 否（adb 是唯一一次） |
| C | 写入中途抛 TouchInjectionError | 不确定 | **直接上抛**，不委托 inner | 否（关键） |

- backend 为 None：所有方法直接委托 inner，行为与现状一致。
- 非触控方法（screenshot、is_online、input_text、start_app、stop_app、display_size）始终直接委托 inner。

## 4. minitouch 指令格式

- 每条指令单行、`\n` 结尾；状态变更必须经 `c` 提交。
- 压力 `P = max(1, min(50, capability.max_pressure))`。

**tap（屏幕点 x,y，映射后 tx,ty，短按 hold≈40–60ms）**：

```text
d 0 <tx> <ty> <P>
c
w <hold>
u 0
c
```

**swipe（(x1,y1)→(x2,y2)，duration_ms）**：

```text
d 0 <tx1> <ty1> <P>
c
m 0 <sx> <sy> <P>
c
w <step_ms>
...（按步数插值，步长建议 ~10–16ms）
m 0 <tx2> <ty2> <P>
c
u 0
c
```

- 指令构建为纯函数：给定 capability、屏幕坐标、时长，输出确定文本，供单测逐字节比对。

## 5. 坐标映射契约

```text
tx = round(x * capability.max_x / (screen_width  - 1))
ty = round(y * capability.max_y / (screen_height - 1))
```

- 输出必须满足 `0 <= tx <= max_x`、`0 <= ty <= max_y`，否则视为映射错误 → TouchUnavailable（回退）。
- 握手阶段若 max_x/max_y 非正或与屏幕分辨率严重不成比例，后端不进入 healthy。

## 6. 事件契约（可观测）

经事件通道上报（与帧源事件同风格），建议事件名与字段：

- `touch-source-state`：`{ state, connected }`
- `touch-stats`：`{ command_count, fallback_count, uncertain_count, reconnect_count }`
- `touch-fallback`：`{ reason, node_id? }`（情形 B）
- `touch-injection-uncertain`：`{ reason }`（情形 C）

事件不得包含凭据、完整 remote URL 或敏感配置。

## 7. 配置契约

- `device.touch_source`: `"adb" | "minitouch"`，默认 `"adb"`。
- `device.touch_assets`: 默认 `assets/runtime/minitouch`。
- 默认 `"adb"` 时不得创建/连接任何触控后端，设备行为与现状完全一致。

## 8. 不变量（测试必须覆盖）

1. 情形 A 全程仅一次注入。
2. 情形 B 回退 adb，全程仅一次注入（adb 那次）。
3. 情形 C 上抛后，FastTouchDevice 不调用 inner、不重试，全程至多一次且结果存疑。
4. backend=None 时与 inner 行为一致；非触控方法恒委托。
5. 坐标映射/指令构建对给定输入确定且边界正确。
