# Benchmark 基线与对比记录（spec 007）

本文件只记录**真机/模拟器实测**数据。未实测的格子一律保持 `待真机`，不得凭合成测试或估算填数（宪章 IV）。

- 设备/环境：雷电模拟器（x86）、720×1280，ADB screencap；具体机器规格与录制日期在实测时补填。
- 命令（仓库根目录）：
  - `uv run python scripts/benchmark_capture.py --channel screencap --frames 100`
  - `uv run python scripts/benchmark_capture.py --channel screencap --frames 100 --contention`
  - `uv run python scripts/benchmark_capture.py --channel screencap --frames 60 --detect`（静止页）
  - 动态组：在采样期间手动切换页面/呼出弹窗，再跑一次 `--detect`。
- 阶段二通道（minicap / scrcpy）为预留位，接入后补列。

## 1. 截图通道延迟（SC-002 依据）

| 通道 | 状态 | p50 (ms) | p95 (ms) | max (ms) | 估算 fps | 录制日期/机器 |
|---|---|---|---|---|---|---|
| screencap（改造前基线） | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 |
| screencap + OnDemandFrameSource（L1） | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 |
| minicap（L2，预留） | 未接入 | — | — | — | — | — |
| scrcpy（L2，预留） | 未接入 | — | — | — | — | — |

## 2. 监测取帧（共享帧 / 固定节拍 / 竞争）

| 场景 | fetch p50 (ms) | fetch p95 (ms) | fetch max (ms) | captures | reuses | 复用率 | 日期 |
|---|---|---|---|---|---|---|---|
| 静止页，无竞争 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 |
| 静止页，`--contention`（动作持锁） | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 |
| 动态切页，无竞争 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 |

目标（SC-002，L1 口径）：取帧 + 单轮检测 P95 ≤ 500ms；动作持锁期间监测不并发截图（复用/排队）。

## 3. 检测侧（探针门控 / OCR 二级化）

| 场景 | 单轮 detect p50 (ms) | p95 (ms) | max (ms) | 模板匹配次数/轮 | OCR 次数/轮 | 探针拒绝/轮 | 命中 | 日期 |
|---|---|---|---|---|---|---|---|---|
| 静止页（改造前基线） | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | — | 0 | 待真机 |
| 静止页（L1 探针 + 帧差，US3 后） | 待真机 | 待真机 | 待真机 | 待真机 | 0（目标） | 待真机 | 0 | 待真机 |
| 动态/弹窗出现（full） | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 |
| 动作前门禁（fast） | 待真机 | 待真机 | 待真机 | 待真机 | 0（契约） | 待真机 | 待真机 | 待真机 |

目标：静止 OCR=0 且单轮耗时下降 ≥90%（SC-003）；弹窗 27→50 时单帧耗时 +≤20%（SC-004）；fast 通道恒 ocr_runs=0（C2）。

## 4. 合成测试已观测（非真机，仅供定位，不计入验收）

- 22 个模板锚点的多点比色探针，对一帧 720×1280 全量 `passes` 单轮约 **1.5ms**（calcHist 实现，预算 5ms 内，见 `tests/test_pixel_gate.py`）。
- 黑帧（FakeDevice）fast 检测：探针把每轮 matchTemplate 从 22 次降到 **1 次**（probe_rejects≈9.5/轮），但剩余 1 次是 `notice` 弹窗**未指定 region 的全屏锚点**（threshold 0.9），全屏 matchTemplate 单轮约 **80ms**。

## 5. 真机待办与风险清单

- [ ] **notice 全屏锚点应收紧为局部 region**：当前 `assets/interrupts/notice/interrupt.yaml` 锚点无 region（全屏匹配，约 80ms/轮），是动作门禁 30ms 预算 fail-open 的主要风险；真机确认公告入口图标位置后补局部 region（或改为局部模板锚点）。
- [ ] 6 个 OCR 弹窗（auction-notice、elf-equipment-full-notice、equipment-inventory-full-notice、inventory-full-notice、knowledge-answer、star-core-full-notice）补模板锚点截图（quickstart §5），US3 OCR 二级化后复测静止 ocr_runs=0。
- [ ] 高阈值但大 region、stable_hits 暂保留 2 的弹窗（dead-revive、get-flower、if-smelt-dragon-furnace、smelt-up、wedding-bless、luckystar-redpacket），真机观察误检后决定是否降为 1。
- [ ] 回填上方 §1–§3 全部 `待真机` 格，并把结论写入 `docs/handoff/`，作为是否启动 L2（minicap/scrcpy）的依据。
