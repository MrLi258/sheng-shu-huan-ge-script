# Contracts: 帧源 / 检测流水线 / 动作前门禁（阶段一）

**Date**: 2026-09-22 | **Feature**: 007-popup-realtime-detection

本期无新增对外 HTTP/CLI 接口，本契约描述三个内部 Python 接口的签名、前置条件、后置条件与不变量。所有接口同步、线程约束见 data-model.md §11。类型注解为契约的一部分。

---

## C1. FrameSource

```python
class FrameSource(Protocol):
    def latest(self, max_age: float | None = None) -> FrameSnapshot: ...
    def capture(self) -> FrameSnapshot: ...
    def stats(self) -> FrameSourceStats: ...
```

**前置条件**
- 底层设备 `is_online()` 为 True（离线时行为同现有 `device.screenshot()`，抛 DeviceError）。

**后置条件 / 不变量**
- `capture()` 每次返回 revision 严格 +1 的新快照；`latest(max_age)` 在帧龄 ≤ max_age 时返回同一 revision（复用），否则返回新 revision。
- `latest(None)`：有缓存即复用、无缓存则 capture；永不返回 None。
- 快照 screen 尺寸为 720×1280（由设备/validate 保证）。
- stats 计数满足 `captures + reuses == latest/capture 总调用数`。

**OnDemandFrameSource 额外约束**
- 仅在 capture 路径调用一次 `device.screenshot()`；复用路径不得触碰设备锁。
- 设备截图异常向上抛 DeviceError，不产生半更新快照（revision 不自增）。

**阶段二兼容契约**：StreamFrameSource 必须满足同一协议；帧流不可用时 latest/capture 退化为 screencap，调用方无感知（SC-007 的两实现结果一致性即指：同一画面下 recognizer 对两种帧源的检出集合相同）。

## C2. 检测流水线（PopupRecognizer 扩展）

```python
class PopupRecognizer:
    def __init__(self, vision: VisionEngine, differ: FrameDiffer | None = None,
                 health: PopupHealthRegistry | None = None,
                 event_sink=None, clock=time.monotonic): ...

    def detect(self, screen: np.ndarray,
               definitions: dict[str, PopupDefinition],
               enabled: Collection[str],
               *,
               mode: str = "full",   # "full" | "fast"
               frame_revision: int = -1,
               differ: FrameDiffer | None = None) -> list[tuple[PopupDefinition, MatchResult]]: ...

    def detect_tracks(self, screen, definitions, enabled, *,
                      mode: str = "full", frame_revision: int = -1,
                      differ: FrameDiffer | None = None,
                      sustain_ids: Collection[str] = ())
        -> tuple[list[tuple[PopupDefinition, MatchResult]], list[str]]: ...
```

`detect` 是 `detect_tracks(..., sustain_ids=())` 的薄包装，丢弃第二个返回值（skipped）。`detect_tracks` 返回 `(found, skipped)`：skipped 为本轮因全局静止 / 锚点区域未变而**未评估**的弹窗 id（data-model §4.1）。

**mode 语义**
- `full`（monitor / drain 扫描用）：帧差 → 探针 → 模板 → OCR，完整流水线。
- `fast`（动作前门禁用）：帧差 → 探针 → 模板；**跳过所有 uses_ocr 的弹窗**；不得调用 ocr_service。

**sustain_ids 语义（仅 monitor 传，工作线程/fast 恒为空）**
- differ 判全局静止或某弹窗锚点区域未变时：若该 id ∈ sustain_ids，做一次廉价在场维持——含模板 gate 的弹窗 `allow_ocr=False`（只探针+模板、零 OCR），纯 OCR 弹窗兜底跑 OCR；维持命中计入 found，维持未命中计入 skipped。
- 不在 sustain_ids 的弹窗在静止/未变时整组跳过并计入 skipped，零模板零 OCR。
- skipped 是"本轮未评估"，调用方（observe）不得据此清空候选命中计数；只有"真评估却未命中"（found 缺席且不在 skipped）才清空。

**前置条件**
- screen 通过 720×1280 校验；enabled 中的未知 id 忽略（沿用现状）。

**后置条件 / 不变量**
- 返回顺序按 priority 降序（沿用现状）。
- all 模式：所有锚点命中才返回该弹窗，且首个模板锚点探针/匹配失败即短路（不跑后续 OCR）；any 模式语义不变。
- 静止帧（differ.is_idle）且 sustain_ids 为空：full 模式返回 `([], 全部 enabled 进 skipped)`，非候选弹窗本轮 template_matches=0、ocr_runs=0；仅 sustain 候选按上节做维持（有模板则零 OCR，纯 OCR 才兜底 OCR）。
- 不传 differ（工作线程复核 / drain 扫描 / fast）：等价无门控，每弹窗都真评估，skipped 恒为空，行为与 US3 之前一致。
- 单弹窗检测抛任何异常：记录 PopupHealth、发 popup-detect-error，**不传播到 detect 之外**；其余弹窗继续检测。
- detect 本身永不因单个弹窗/单次 OCR 失败而抛异常（配置级加载错误仍在 load_interrupts 阶段暴露）。
- fast 模式下 ocr_runs 必须恒为 0（测试断言）。
- MatchResult.screen_revision 在 monitor/handler 填充 frame_revision（沿用现有 replace 机制）。

**OCR 锚点条件求值**：以 `evaluate_condition(condition: str, values: dict[str, bool]) -> bool` 取代 eval；非法表达式在 load_interrupts 拒绝（现有白名单校验保留），求值器不访问任何外部名字。

## C3. 动作前门禁（NestedPopupHandler.action_gate）

```python
class NestedPopupHandler:
    def action_gate(self, executor: WorkflowExecutor, *,
                    node_id: str, action_kind: str) -> ActionGateResult: ...
```

**前置条件**
- 在工作线程调用；调用点位于禁点检查之后、设备动作发出之前。
- action_kind ∈ {"tap", "input-text", "swipe"}。

**行为序列**
1. `_guard(context)`（错误态/超时/链上限检查，沿用）。
2. `_drain(scan=False)`：处理全部已 pending 弹窗（含 monitor 入队）。
3. 取 `frame.capture()` 新帧，跑 recognizer.detect(mode="fast")；命中经 observe 入稳定流程后再 drain 处理（fast 通道命中的弹窗若 stable_hits=2，门禁当轮是否立即处理：**当轮立即处理一次**——门禁场景以 fresh 帧模板命中为准入，避免动作窗口漏拦；该豁免仅作用于 fast 通道并记入 instant_detected）。
4. 汇总 ActionGateResult。

**后置条件 / 安全不变量**
- 返回 allowed=True 时：pending 队列为空且 fast 检测无命中；此后 executor 方可发设备动作。
- 处理了弹窗时返回 allowed=False，executor 必须放弃本次已定位坐标、重新定位/重试（不得带着旧坐标补发点击）。
- DRY_RUN：drain 与 fast 检测可扫描/发事件，但不调用任何设备动作、不执行弹窗工作流（沿用 _drain 中 DRY_RUN 早退语义）。
- 禁点检查顺序不变：禁点异常优先于门禁放行（门禁不绕过宪章原则 II）。
- fast 检测总耗时超过 30ms（p95 目标，硬上限可设 50ms）：budget_exceeded=True，跳过当轮 instant 检测直接按 drain 结果放行并发事件；门禁自身不得让动作卡顿超过硬上限。
- 门禁只触发已定义弹窗的既有处理工作流，不产生任何新点击坐标。

**executor 接入契约**
- tap/input-text/swipe（含 swipe 的 tap_at_end/release 追加动作）发出设备调用前必须经过 action_gate；现有 `preemption.checkpoint` 语义保留在 gate 内部链路中，不允许出现"绕过 gate 的真实动作"路径（DRY_RUN 除外，其本来就不发动作）。
- CONFIRM 模式：门禁在用户确认之后、动作发出之前执行（保证确认时画面状态与动作一致）。

## C4. 模板缓存（VisionEngine）

```python
class VisionEngine:
    def invalidate_template_cache(self, path: Path | None = None) -> None: ...
```

- match/find_all/best_confidence 读缓存：key 为绝对路径字符串，命中条件含文件 mtime 未变；mtime 变化自动重读。
- 缓存只读使用模板数组，调用方不得修改返回的 ndarray。
- 热更弹窗定义（daemon.refresh_interrupts）后必须调用 invalidate_template_cache(None) 全量失效。

## C5. 验收可测试性契约

- 以上全部接口必须可用 FakeDevice + 合成 ndarray（纯色底 + 模板贴入/抹除序列）在无 ADB 环境测试。
- 时间相关行为（熔断 30s、帧龄、stable_hits）经注入 clock 控制，禁止真实 sleep。
- SC-001 的 100 次注入试验以参数化测试表达：随机在动作节点前插入弹窗帧，断言 FakeDevice.actions 中无弹窗帧上的 tap/swipe。

## C6. 处理后关闭验证（NestedPopupHandler._handle）

弹窗处理工作流返回成功仅表示其节点（通常是点击关闭）执行完毕，**不代表弹窗已从画面消失**：坐标漂移、需点空白、关闭动画、多实例堆叠、点击节点 `on_error: skip-node` 都会造成"假成功"。真机曾出现 usable-items 被 started/finished(success) 431 次却始终在场，挤占全部检测节拍，使其他弹窗堆积漏检、主任务在弹窗未清时继续而 OCR 失败。

**行为序列**
1. 处理前 fresh confirm（沿用）；confirm 已消失则 popup-stale-discarded。
2. invoke 处理工作流；等待 `POST_HANDLE_SETTLE_SECONDS`（关闭动画）后 fresh screenshot + `detect((key,))` 复核（不传 differ，事件驱动完整检测）。
3. 复核仍在场，按弹窗属性分两种（均在同一次 episode、同一 stack 帧内重复 invoke → settle → 复核，key 始终在 stack，monitor `observe` 不会对其重复入队）：
   - **stackable=true（同类堆叠，如积压红包）**：一次工作流消一个、露出下一个同类弹窗属正常，持续处理直到该 id 清空，invoke 次数上限 `STACKABLE_MAX_INSTANCES=50`。
   - **stackable=false（默认，点击未生效/需点空白的假成功）**：invoke 总次数至多 `POST_HANDLE_MAX_ATTEMPTS=3`（含首次）。
4. 每次重复前检查单弹窗 `timeout_seconds` 与 `chain_timeout_seconds`，超限即停止。
5. 达到对应上限或超时、复核仍在场：抛 `WorkflowError`、置 `automation_blocked`（fail-closed），经 drain/handle_request 发 popup-blocked-stage；既不让假成功无限空转，也不让异常无限堆叠失控，且不带未清弹窗继续主任务。

**后置条件 / 不变量**
- `_handle` 返回 True **当且仅当**处理后 fresh 复核该 key 已消失。
- 处理后该 key 消失但出现其他弹窗：本弹窗算成功，新弹窗由后续 `_drain` candidate/scan 处理（嵌套语义不变）。
- 每次 invoke 都以"最近一次 confirm/复核确认在场"为前提，不对未确认在场的弹窗重复点击。
- `stackable` 在 interrupt.yaml 显式声明（默认 false），只给"确认会同类堆叠"的弹窗置 true；加载器校验其为布尔值，也可在工作台弹窗设置面板直接勾选。
- DRY_RUN 不进入 _handle（沿用 _drain 的 DRY_RUN 早退）。
- 常量：`POST_HANDLE_MAX_ATTEMPTS=3`、`POST_HANDLE_SETTLE_SECONDS=0.3`、`STACKABLE_MAX_INSTANCES=50`（先具名常量，benchmark 后再决定是否进 config）。
