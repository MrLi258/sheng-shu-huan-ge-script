# Data Model: 弹窗近实时检测与动作前门禁（阶段一）

**Date**: 2026-09-22 | **Feature**: 007-popup-realtime-detection

本期不引入数据库或新持久化文件，所有新增实体为运行时内存对象；弹窗定义仍是 `assets/interrupts/<id>/interrupt.yaml`（schema_version 2），仅可能新增可选字段。现有实体（`PopupDefinition`、`MatchResult`、`InterruptRequest`、`NestedPopupHandler` 的 hits/episodes/pending/stack）保持不变，本文只列新增/扩展部分。

---

## 1. FrameSnapshot（新增，frame.py）

最新画面的不可变载体。

| 字段 | 类型 | 说明 / 校验 |
|---|---|---|
| screen | np.ndarray | BGR 图像，720×1280×3；由 VisionEngine.validate_screen 校验 |
| revision | int | 单调递增，每次真实截图 +1；复用帧不变。与 TaskContext.screen_revision 同源 |
| captured_at | float | clock.monotonic() 秒；帧龄 = now - captured_at |

不变量：同一 revision 的 screen 内容必须相同（capture 才产生新 revision；latest 复用不复制语义，调用方不得写图像）。

## 2. FrameSource（协议）与 OnDemandFrameSource（新增，frame.py）

```text
Protocol FrameSource:
    latest(max_age: float | None = None) -> FrameSnapshot
    capture() -> FrameSnapshot
    stats() -> FrameSourceStats
```

`OnDemandFrameSource(device: AndroidDevice, clock=time.monotonic)`：

| 内部状态 | 类型 | 说明 |
|---|---|---|
| _lock | RLock | 保护缓存帧与计数；设备调用仍经外层 SynchronizedDevice 锁 |
| _latest | FrameSnapshot \| None | 最近一帧 |
| _captures / _reuses | int | 真实截图次数 / 复用次数 |
| _capture_seconds | 累积与分布 | 单次截图耗时（用于 p50/p95） |

行为：
- `capture()`：持锁调 `device.screenshot()`，revision+1，更新 _latest 与计数。
- `latest(max_age)`：_latest 存在且（max_age 为 None 或帧龄 ≤ max_age）→ 复用（_reuses+1）；否则等价 capture()。
- 首帧未就绪时 latest() 必须 capture，不返回 None。

阶段二 `StreamFrameSource` 实现同一协议：latest 读帧流缓冲（不抢设备锁），capture() 退化为 screencap 兜底。

## 3. FrameSourceStats（新增）

| 字段 | 类型 | 说明 |
|---|---|---|
| captures | int | 真实截图次数 |
| reuses | int | 复用次数（复用率 = reuses/(captures+reuses)） |
| capture_ms_p50/p95 | float | 截图耗时分布（滑动采样或全量，上限 N 条） |
| frame_age_ms | float | 最近一次 latest 调用时的帧龄 |

## 4. FrameDiffer（新增，frame.py）

| 字段/参数 | 默认 | 说明 |
|---|---|---|
| grid_cols / grid_rows | 12 / 20 | 降采样网格（每格 60×64 像素） |
| change_threshold | 待定（默认灰度差 >25 的像素占比 >2%） | 单格"变化"判据 |
| global_idle_ratio | 待定（默认变化格占比 < 3%） | 全局静止判据 |

输出 `FrameDiff`：

| 字段 | 类型 | 说明 |
|---|---|---|
| changed_cells | np.ndarray[bool] | shape (grid_rows, grid_cols) |
| changed_ratio | float | 变化格占比 |
| is_idle | bool | 全局静止 → 整轮检测跳过 |
| region_changed(region: NormalizedRegion) | bool | 锚点 region 覆盖的格子是否有变化 |

首帧（无上一帧）一律视为非静止（is_idle=False），避免启动漏检。阈值集中为具名常量，调优后如需暴露再进 config。

### 4.1 静止帧候选维持（sustain，US3 正确性修正）

弹窗是**静态 UI**：弹出当帧命中后画面随即静止，下一拍 `is_idle=True` 会整轮返回空。若把"没评估"等同于"弹窗消失"，`observe` 会清空命中计数，`stable_hits>=2` 永远凑不齐（真机背包满弹窗漏检即此因）。修复引入三态区分：

- **命中 found**：真评估且在场；
- **未命中**：真评估且不在场（变化帧、探针 reject、OCR 不匹配）→ 才允许清空候选；
- **门控跳过 skipped**：因全局静止 / 锚点区域未变而**本轮没评估**，不等于消失，候选计数保持。

monitor 每拍先从 `NestedPopupHandler.sustain_ids()` 取"已命中 ≥1 但尚未稳定、且不在处理栈"的候选，作为 `sustain_ids` 传入检测。静止/区域未变时对这些候选做廉价**在场维持**：

- 候选含模板 gate 锚点：只跑探针+模板（`allow_ocr=False`），零 OCR；
- 候选是纯 OCR 弹窗（无模板）：兜底再跑一次 OCR（正确性优先，候选数量少）；
- 维持命中 → 计入 found（凑 stable_hits）；维持未命中 → 保守计入 skipped（不清零），交下一变化帧完整检测与动作前 fresh 复核裁决。

非候选弹窗在静止帧照常整组跳过并计入 skipped。`detect_tracks(...) -> (found, skipped)`；旧 `detect(...) -> found` 包装它并丢弃 skipped，工作线程复核/扫描、fast 门禁、benchmark 签名不变。

## 5. PixelProbe（新增，vision.py）

模板加载期从模板图自动派生，运行期不可变。

| 字段 | 类型 | 说明 |
|---|---|---|
| points | tuple[(dx, dy, bgr, tolerance), ...] | dx/dy 为相对模板左上角的像素坐标；K=5~8：四角内缩 2px、中心、与中心灰度差最大点 |
| default_tolerance | int=18（每通道） | BGR 三通道绝对差均 ≤ tolerance 记该点命中 |

方法：`passes(screen, pixel_region) -> bool`，NumPy 向量化；要求所有点命中（AND）。模板小于 K 像素时退化为可用点数；模板极小（<3×3）则探针返回 True（不门控，直接走模板匹配）。

探针派生失败（读图失败等）不在加载期静默：按现有 VisionError 路径报配置错误。

## 6. PopupDefinition 扩展（interrupts.py）

新增全部为可选、可派生字段，**不要求改 interrupt.yaml schema**：

| 字段 | 来源 | 说明 |
|---|---|---|
| template_probes | tuple[PixelProbe \| None, ...] | 加载期对模板锚点一一预构建；OCR 锚点为 None |
| anchor_regions | tuple[NormalizedRegion, ...] | 从锚点提取的 region（模板锚点即 spec.region；OCR 锚点即配方 region），供帧差分区判定 |

`stable_hits` 沿用现有字段（数据层显式调整，无新字段）。

## 7. PopupHealth（新增，interrupts.py / recognizer 持有）

每个弹窗一条，单弹窗异常隔离的状态载体。

| 字段 | 类型 | 说明 |
|---|---|---|
| state | enum | healthy / failing / circuit_open |
| consecutive_failures | int | 连续失败计数；成功一轮清零 |
| last_error | str \| None | 最近错误消息（不得含凭据/截图 base64） |
| last_failed_at | float \| None | |
| circuit_opened_at | float \| None | |
| total_failures | int | 累计计数（观测用） |

状态迁移：

```text
healthy --检测异常--> failing（计数+1，事件 popup-detect-error）
failing --连续失败 >= 5--> circuit_open（记录时间，事件 popup-circuit-open）
circuit_open --30s 到期--> healthy（half-open 隐式实现：下一轮直接重试一次）
failing/circuit_open --该弹窗检测成功--> healthy（清零，事件 popup-recovered）
```

- circuit_open 期间跳过该弹窗（计入 stats.circuit_skipped），不影响其他弹窗。
- 熔断阈值（5 次）与冷却（30s）为具名常量。
- 健康状态只读暴露给 monitor/daemon（本期经事件与 stats，不新增 HTTP 路由）。

## 8. DetectionStats（新增，recognizer/monitor 持有）

| 字段 | 说明 |
|---|---|
| rounds | 检测轮次 |
| round_ms_p50/p95/max | 单轮 detect 耗时 |
| idle_skips | 全局静止跳过轮次 |
| region_skips | 分区帧差跳过弹窗次 |
| probe_rejects | 探针拒绝的模板锚点次 |
| template_matches | 实际 matchTemplate 次 |
| ocr_runs | 实际 OCR 调用次（验收：静止为 0、非弹窗场景大幅下降） |
| circuit_skipped | 熔断跳过次 |
| detected_total | 命中弹窗次（含静止帧维持命中；是"命中轮次"而非去重弹窗数） |

检测入口分两级（见 §4.1）：`detect_tracks(..., sustain_ids=()) -> (found, skipped)` 供后台 monitor 使用，`skipped` 是本轮因门控未评估的弹窗 id（不新增 stats 计数，idle/region 跳过仍计入 idle_skips/region_skips）；`detect(...) -> found` 供工作线程/fast/复核，等价 `sustain_ids=()` 且丢弃 skipped。`idle_skips/region_skips` 统计的是"门控触发次数"，维持命中不抵消这两个计数。

## 9. ActionGate 结果（新增，popup_handler.py）

`action_gate(executor, *, node_id, kind) -> ActionGateResult`

| 字段 | 类型 | 说明 |
|---|---|---|
| allowed | bool | False 时 executor 不得发出设备动作（弹窗已接管处理，节点重试/重定位） |
| drained | list[str] | 本次 drain 处理的弹窗 ID |
| instant_detected | list[str] | 快速检测新发现并处理的弹窗 ID |
| fast_scan_ms | float | 快速检测耗时；超 30ms 预算时 budget_exceeded=True |
| budget_exceeded | bool | 超预算时只完成 drain 即放行（记指标） |

快速检测构造的是**临时 recognizer 视图**：复用同一 FrameDiffer/探针/模板缓存，但过滤掉含 OCR 锚点的弹窗（定义级标记 `uses_ocr: bool`，加载期派生）。

## 10. 事件（event_sink，复用现有机制）

新增事件名与载荷：

| 事件 | 载荷 |
|---|---|
| popup-detect-error | popup_id, error, consecutive_failures |
| popup-circuit-open / popup-recovered | popup_id |
| popup-monitor-stats | FrameSourceStats + DetectionStats 快照（周期，如每 30s） |
| popup-action-gated | node_id, action_kind, drained[], instant_detected[], fast_scan_ms |

现有 popup-detected/popup-started/popup-finished 等事件语义不变。

## 11. 线程与所有权

| 组件 | 线程 | 可取帧 | 可操作设备 |
|---|---|---|---|
| OnDemandFrameSource | 被两线程共享（内部锁） | capture/latest | 仅截图 |
| PopupMonitor | popup-monitor 守护线程 | latest(max_age) | **否**（铁律不变） |
| WorkflowExecutor + NestedPopupHandler | 工作线程 | capture/latest + drain/action_gate | 是（经现有授权链） |

FrameDiffer 实例只被 monitor 线程使用（后台检测流水线）；action_gate 的快速检测在工作线程上使用独立 FrameDiffer 或对同一帧做一次性 diff（无状态调用），避免跨线程共享。

候选维持的跨线程数据流（§4.1）：monitor 每拍调用 `NestedPopupHandler.sustain_ids()` 只读快照（handler 内部同一把锁保护 hits/episodes/stack），据此在本线程的 detect_tracks 内做维持评估，再把 `(found, skipped)` 回传 `observe(found, skipped)`（observe 在同一把锁内更新 hits）。monitor 全程**只检测、不操作设备**的铁律不变；sustain 只是读取候选 id 与回传统计，不触碰设备与处理栈。工作线程的 drain/action_gate 不传 differ、不传 sustain_ids（事件驱动检测必须出完整结果），其 observe 调用 skipped 默认为空，保持"未命中即清空"旧行为。
