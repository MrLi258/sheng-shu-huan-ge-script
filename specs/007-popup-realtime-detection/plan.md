# Implementation Plan: 弹窗近实时检测与动作前门禁（阶段一）

**Branch**: `feat/popup-realtime` | **Date**: 2026-09-22 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `specs/007-popup-realtime-detection/spec.md`

## Summary

阶段一不更换画面获取通道（仍为 ADB `exec-out screencap`），通过五项改造把弹窗"出现→入队"延迟从现状 2.6~5s 压到 P95 ≤ 500ms，并从结构上保证弹窗遮挡下不发出错误动作：

1. **帧源抽象与共享帧**：新增 `FrameSource`，统一"最新画面"入口（画面 + 单调序号 + 时间戳 + 帧龄）。工作线程截图写入共享帧，监测线程优先复用同序号帧、帧龄超阈值才自取（保证长等待可独立检测）。阶段二的常驻帧流只是该接口的另一个实现。
2. **分级检测流水线**：分区帧差门控 → 锚点像素探针（多点比色）→ 模板匹配 → OCR；静止画面零模板/OCR 调用，OCR 仅在粗筛命中后执行。
3. **模板内存缓存**：加载后复用，按文件 mtime 失效。
4. **动作前门禁**：tap/swipe/input 发出前先 drain 弹窗队列，再对当前最新帧做一次不含 OCR 的快速即时检测；命中则先处理弹窗。
5. **异常隔离与可观测**：单弹窗识别失败不杀监测线程；输出帧龄、检测耗时、门控跳过、门禁拦截等指标。

## Technical Context

**Language/Version**: Python 3.12（`>=3.12,<3.13`），前端 React 19（本特性不改前端）

**Primary Dependencies**: OpenCV（模板匹配/图像运算）、NumPy、RapidOCR（仅在粗筛命中后调用）、FastAPI（指标只读复用现有工作台）

**Storage**: 无新增持久化；弹窗素材与定义沿用 `assets/interrupts/`；指标仅内存计数 + 现有 event_sink 事件

**Testing**: pytest + FakeDevice 合成帧（门禁、门控、帧源、异常隔离全部合成测试）；真机延迟由 benchmark 脚本实测

**Target Platform**: Windows + 雷电模拟器（ADB 720×1280）

**Project Type**: 本地 CLI/工作台应用（库 + FastAPI）

**Performance Goals**: 弹窗出现→入队 P95 ≤ 500ms（27 弹窗、现有截图通道）；静止画面模板/OCR 调用为 0；单帧像素门控总成本 < 5ms；27→50 弹窗单帧耗时增长 ≤ 20%

**Constraints**: 不引入阶段二的帧流/原生依赖；单设备单上下文；监测线程不得操作设备；动作前 fresh 复核保留；禁点检查优先级不得被门禁改变

**Scale/Scope**: 27 个弹窗定义（其中 6 个 OCR 锚点弹窗）；改动覆盖 device/vision/orchestration/workflow/workbench 装配层，新增 1 个帧源模块、1 个 benchmark 脚本与约 5 个测试文件

## Constitution Check

*GATE：阶段一设计逐条对照宪章五原则*

| 原则 | 合规性设计 |
|---|---|
| I. 视觉确认后行动 | 动作前门禁是该原则的强化：动作发出前必须确认画面无弹窗；`_handle` 的 fresh-screenshot 复核保留；门禁只拦截与触发已定义弹窗工作流，不产生新的固定坐标盲点 |
| II. 安全边界不可绕过 | 门禁位于禁点检查同一动作路径上，不绕过、不降级禁点；门禁不得自动放行付费/分解等禁点区域动作；dry-run/confirm/execute 三级授权语义不变（DRY_RUN 下门禁只扫描不动作） |
| III. 设备与业务逻辑解耦 | `FrameSource` 是新设备适配层能力，业务与监测只依赖"取最新帧"接口；阶段二帧流 = 新增帧源实现，不改弹窗定义与处理；所有设备调用仍经 `AndroidDevice`/`SynchronizedDevice` |
| IV. 分层测试是合并门槛 | 帧源去重/帧龄、像素探针、分区帧差、门禁拦截、异常隔离全部用 FakeDevice/合成图单测；现有 330 测试必须全绿；修一个缺陷加一个回归测试；真机 P95 用 benchmark 与人工场景验证 |
| V. 失败必须可诊断 | 帧源失败、帧龄老化、单弹窗识别连续失败均有明确状态/计数/事件；监测线程不再因单点异常静默死亡；门禁拦截可追溯（事件含弹窗 ID 与动作节点） |

无宪章例外，Complexity Tracking 表为空。

## 现状关键事实（代码核对，2026-09-22）

- `TaskContext.screenshot()`（runtime.py:122）每次都真实截图，已有 `last_screen/screen_revision/invalidate_visual_state`，但监测线程不经 context，直接 `device.screenshot()`（popup_monitor.py:34），两条截图路径抢 `SynchronizedDevice` RLock。
- 监测周期 = 截图 + 全量 detect + `wait(interval)`；`detect`（interrupts.py:100）对 6 个 OCR 锚点弹窗每帧各跑一次 RapidOCR；OCR 异常 `raise VisionError`（interrupts.py:118）→ monitor `_run` 捕获后 `on_error` 并 `return`，监测线程死亡、全局阻断。
- `vision.match/find_all/best_confidence` 每次 `cv2.imread`（vision.py:47/92/100）。
- 消费侧：节点边界与 `_sleep` 经 `_checkpoint` → `nested.checkpoint` → `_drain(scan=False)`（只处理 pending）；但 tap/input/swipe 发出前（executor.py:436/454/469）只调 `preemption.checkpoint`，**不 drain 弹窗、不做即时检测**；click 在 `_point()` 定位到 tap 之间存在时间窗。
- `nested._handle` 动作前已强制 fresh screenshot 复核（popup_handler.py:96），保留。
- `all` 锚点模式首锚不中即 break（interrupts.py:121）——OCR 锚点前若放置模板锚点，模板不中天然不跑 OCR（数据层二级化，零新机制）。
- `MatchResult.screen_revision` 字段已存在（vision.py:30）。

## 阶段一设计

### 1. 帧源抽象（新增 `src/shengshu_bot/frame.py`）

```text
FrameSnapshot(screen: ndarray, revision: int, captured_at: float)
FrameSource(Protocol):
    latest(max_age: float | None = None) -> FrameSnapshot   # 取最新帧；超龄则触发刷新
    capture() -> FrameSnapshot                              # 强制新帧（等价原 screenshot）
    stats() -> FrameSourceStats
OnDemandFrameSource(device, clock=time.monotonic):
    - 内部 RLock + 最近帧缓存；capture() 调 device.screenshot()，revision 单调递增
    - latest(max_age)：缓存帧龄 ≤ max_age 直接返回（不抢设备锁）；否则 capture()
    - 记录截图次数、复用次数、截图耗时、当前帧龄
```

- `TaskContext` 持有一个 `FrameSource`：`context.screenshot()` 改为 `frame.capture()` 并维护 `last_screen/screen_revision`（事件发布语义不变）。
- `PopupMonitor._run` 改为 `frame.latest(max_age=poll_interval)`：工作线程刚截过的帧被直接复用；业务长等待/静止时 monitor 自行 capture（满足 FR-004）。
- 阶段二扩展点（本期不实现）：`StreamFrameSource` 从常驻帧流缓冲取帧、`capture()` 退化为按需兜底；`FrameSource` 接口不变。

### 2. 分区帧差与像素探针（vision.py 扩展 + frame.py）

- `FrameDiffer`：保存上一帧降采样灰度图（建议 12×20 网格），输出全局变化比例与每格"是否变化"位图；提供 `region_changed(region) -> bool`。
- `PixelProbe`：模板加载时抽取 K（默认 5~8）个特征像素（四角内缩点 + 中心 + 最高对比点），保存相对坐标、BGR 值与容差；`passes(screen, region) -> bool` 为纯 NumPy 向量化比较，单次微秒级。
- 模板锚点在加载期（`load_interrupts`）预构建探针并绑定其归一化 region；OCR 锚点探针缺省（由分区帧差与数据层模板粗筛覆盖）。

### 3. 分级检测流水线（interrupts.py 重写 detect，对外签名兼容）

```text
对每一轮检测：
  frame_diff = differ.update(screen)
  若全局无变化（低于阈值）→ 直接返回 []（跳过全部模板/OCR）
  对每个启用弹窗（单弹窗 try/except，异常隔离）：
    若该弹窗全部锚点所在网格均无变化 → 跳过
    模板锚点：PixelProbe 不过 → 记门控拒绝并跳过该锚点（all 模式等价 break）
    PixelProbe 通过 → 模板匹配（模板走缓存）
    OCR 锚点：仅当同弹窗模板锚点全部通过（all 模式既有语义）才执行 OCR
  返回命中列表（排序不变）
```

- OCR/模板异常：写入 `PopupHealth[popup_id]`（连续失败数、最近错误、时间戳），发 `popup-detect-error` 事件，**不再外抛**；连续失败超阈值时该弹窗临时熔断 N 秒（避免坏锚点每轮刷异常），到期自动重试。
- `eval()` 替换为白名单布尔求值小函数（仅支持 accepted/matched/and/or/not/括号）。
- 删除重复 `import re`。

### 4. 模板缓存（vision.py）

- `VisionEngine` 内 `dict[str, tuple[float, ndarray]]`（路径 → mtime + 图像），`match/find_all/best_confidence` 读缓存；提供 `invalidate_template_cache()`，工作台热更素材/弹窗定义后调用。

### 5. 动作前门禁（executor.py + popup_handler.py）

- 新增 `NestedPopupHandler.action_gate(executor)`：
  1. `_drain(scan=False)` 处理已 pending 弹窗（复用现有逻辑）；
  2. 取当前最新帧跑一次**快速检测**：仅帧差+探针+模板，明确排除 OCR 锚点弹窗（OCR 弹窗由后台监测负责，避免动作路径阻塞百毫秒级）；
  3. 命中即入 observe 稳定流程并立即 drain 处理；无命中放行。
- executor 的 tap（:436）、input_text（:454）、swipe（:469/471-477 含追加动作）发出设备调用前统一调用门禁（替换现有仅 `preemption.checkpoint` 的写法）；DRY_RUN 下只扫描记录、不处理、不发动作。
- 门禁耗时预算：快速检测 P95 ≤ 30ms（探针级），超预算只保留 drain pending、不阻塞动作，并记录指标（宁可让后台监测兜底，也不引入卡顿）。

### 6. 数据层：OCR 弹窗补粗筛模板

- 6 个 OCR 锚点弹窗（auction-notice、elf-equipment-full-notice、equipment-inventory-full-notice、inventory-full-notice、knowledge-answer、star-core-full-notice）逐一核对现有素材，能复用 anchors/states/actions 图的直接在 `interrupt.yaml` 的 OCR 锚点前加模板锚点（all 模式）；无可用图的列入 quickstart 真机采集清单，由用户配合补图。

### 7. 可观测指标

- `FrameSourceStats`（截图/复用次数、截图耗时分布、帧龄）、`DetectionStats`（轮次耗时、门控拒绝数、模板匹配数、OCR 次数、熔断数）、门禁拦截计数；经 event_sink 发 `popup-monitor-stats`/`popup-action-gated` 事件；本期以日志/事件为主，工作台面板展示留后续。

### 8. 截图通道 benchmark（新增 `scripts/benchmark_capture.py`）

- 阶段一只测现状通道：连续 N 次 `screencap` 的 p50/p95/单次耗时/估算帧率、加锁竞争下工作线程模拟动作时的监测延迟。
- 预留 `--channel screencap` 参数，阶段二补 scrcpy/minicap 实测对比（research.md 记录选型标准）。

## Project Structure

### Documentation (this feature)

```text
specs/007-popup-realtime-detection/
├── spec.md / plan.md / research.md / data-model.md / quickstart.md
├── contracts/pipeline-and-gate.md
├── checklists/requirements.md
└── tasks.md（$speckit-tasks 产出）
```

### Source Code

```text
src/shengshu_bot/
├── frame.py                         # 新增：FrameSnapshot/FrameSource/OnDemandFrameSource/FrameDiffer
├── vision.py                        # 模板缓存(mtime 失效) + PixelProbe
├── runtime.py                       # TaskContext 持有 FrameSource，screenshot() 走帧源
├── device.py                        # 不改接口（FakeDevice 供帧源测试）
├── orchestration/
│   ├── interrupts.py                # 分级流水线 detect + 异常隔离/熔断 + 安全条件求值
│   ├── popup_monitor.py             # 消费 FrameSource.latest()，指标，不再因单弹窗异常死亡
│   └── popup_handler.py             # action_gate 动作前门禁；删除旧 PopupHandler 死代码
├── workflow/executor.py             # tap/input/swipe 前动作门禁
└── workbench/daemon.py              # 装配 FrameSource 并注入 context/monitor；热更清缓存
scripts/benchmark_capture.py         # 新增：截图通道/检测延迟实测
tests/                               # 新增 test_frame_source/test_pixel_gate/test_frame_differ/
                                      # test_popup_action_gate/test_recognizer_isolation 等
```

**Structure Decision**：沿用现有单一 `src/shengshu_bot` 包布局；帧源是跨 device/orchestration/workflow 的共享能力，放包根 `frame.py`（与 device.py/vision.py 同级），不新增子包。

## 阶段划分与交付里程碑

- M1（地基）：FrameSource + 共享帧 + 模板缓存 + benchmark 基线数据；现有测试全绿。
- M2（检测流水线）：帧差 + 像素探针 + OCR 二级化 + 异常隔离/熔断 + 指标；合成测试覆盖。
- M3（动作前门禁）：action_gate 接入三类动作 + DRY_RUN 语义；100 次注入试验 0 误动作。
- M4（数据与真机）：6 个 OCR 弹窗粗筛模板补齐/列采集清单；真机 P95 实测、门禁场景实测；handoff 记录数据，据此决定是否启动阶段二。

## Complexity Tracking

无宪章违规，无需豁免。
