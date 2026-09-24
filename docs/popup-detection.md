# 弹窗近实时检测与处理机制

本手册记录 spec 007 落地后的**稳定机制**（低频变化），用于理解弹窗从"被发现"到"被处理"的完整链路。当前进度见 `docs/handoff/`，配方见 `assets/interrupts/`。

## 1. 两条线程与铁律

- **popup-monitor 线程（只检测、不动作）**：经帧源 `latest()` 取最新帧 → `PopupRecognizer` 检测 → 命中后把证据提交给 `RuntimeArbiter` 队列。该线程没有任何点击/输入 API。
- **工作线程**：执行工作流，每个设备动作发出前过 `action_gate`；`NestedPopupHandler` 负责 drain 队列与嵌套弹窗处理。
- 铁律：监测线程绝不操作设备；任何点击前必须以 fresh screenshot 复核弹窗仍在。

## 2. 帧源 FrameSource（`src/shengshu_bot/frame.py`）

统一最新画面入口，业务/检测/门禁对具体实现零感知：

- 工作线程 `context.screenshot()` → `frame_source.capture()`；监测线程 → `frame_source.latest(max_age=period)`，帧龄内复用同一 `revision`。
- **OnDemandFrameSource**：按需 `screencap`，帧龄内复用；是永久保留的降级兜底。
- **StreamFrameSource**：minicap 常驻 JPEG 帧流，走**独立 adb socket**（不经 `SynchronizedDevice` 全局锁）。断线指数退避重连（封顶 30s）；帧龄看门狗在稳态 >3s、首帧 >15s 判定卡死并主动重连；等待/重连期间 `capture()` 自动降级 screencap，不向上抛错。
- `build_frame_source(...)` 是唯一构造工厂，按配置 `frame_source: on-demand|stream` 选择；stream 模式自动注入 OnDemand 作兜底。
- 帧源连接/重连/降级统一发 `frame-source-event`（具体阶段在 message 中）。

允许直接 `device.screenshot()` 的白名单例外：`cli.py doctor` 自检、`server.py` 工作台手动采集、`scripts/` 测量脚本。

## 3. 检测分级流水线（full 模式）

`FrameDiffer`（12×20 降采样灰度网格）→ 全局静止直接返回 `[]` → 逐弹窗分区帧差、跳过未变化 region → 像素探针 → 模板匹配（带缓存）→ OCR（仅当同一弹窗的模板锚点已通过才执行）。

- 静止画面模板/OCR 调用为 0，检测 CPU 大幅下降。
- **fast 模式**（门禁快检）：跳过 OCR 类弹窗，30ms 预算 / 50ms 硬上限；超预算则放行动作并标记 `budget_exceeded`，避免门禁本身拖慢操作。

## 4. 像素探针 PixelProbe

模板匹配前的廉价粗筛，只在锚点 region 内取代表色比对（默认 tolerance=18）：

- **取样稳健**：候选 = 四角内缩 + 中心 + 稀疏网格，只保留 3×3 邻域内成簇（每通道差 ≤25）且 ≥3 像素的稳定结构色，剔除孤立 1–2 像素杂色；"最大对比特征点"只在成簇点内取。
- **判定保守**：代表色命中比例 ≥0.6 即放行；背景整体不在场（命中 <0.6）仍拒绝，粗筛不失效。
- 目的：文案/局部色块随版本变化不再误杀，而弹窗整体底板不在时仍能挡住。

## 5. 动作前门禁 action_gate

`tap / input_text / swipe` 发出设备调用前统一执行：

1. `_guard`：单弹窗正在处理的保护，防止递归/重入；
2. `drain(scan=False)`：清空已排队弹窗；
3. `capture()` 取最新帧做 fast 快检；
4. 快检命中的新弹窗立即入队并 drain；
5. 汇总 `ActionGateResult.allowed`。

- `allowed=False` 时**放弃已定位坐标**并重定位/重试，禁止补发旧坐标；fast 命中豁免 `stable_hits` 当轮处理（记入 `instant_detected`）。
- 每次门禁发 `popup-action-gated`（node_id / action_kind / allowed）。

## 6. 健康熔断与异常韧性

- 单弹窗识别失败被逐弹窗 try/except 隔离，不影响其余弹窗、不外抛。
- `PopupHealth`：连续 5 次失败熔断 30s，状态迁移 `healthy → failing → circuit_open → half-open → healthy`，熔断期跳过该弹窗；事件 `popup-detect-error` / `popup-circuit-open` / `popup-recovered`。
- `popup_monitor._run` 区分故障级别：设备/帧源级 `DeviceError` 有限退避重试、连续 6 次 fail-closed 停止（等人工/重启）；识别级错误不杀监测线程。

## 7. 超时语义

- 单弹窗 `timeout` 用 `_ProcessingTimer` 的**有效处理时间**：锁等待、截图挂起期间计时器 pause，不计入超时，避免"画面已关闭却报超时"。
- `chain_timeout` 保持墙钟总时长，作为整条弹窗处理链的最终安全闸。

## 8. 指标与事件

- 周期 30s 发 `popup-monitor-stats`，载荷含检测流水线 `DetectionStats` 与帧源 `FrameSourceStats` 快照。
- 处理链关键事件：`popup-detected` / `popup-candidate-stable` / `popup-queued`、`popup-started`(`popup-handling-started`)、`popup-finished`(`popup-handling-finished`)、`popup-stale-discarded`、`popup-action-gated`、`frame-source-event` 与健康三件套。
