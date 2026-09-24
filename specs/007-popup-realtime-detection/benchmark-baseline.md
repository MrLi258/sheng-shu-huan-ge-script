# Benchmark 基线与对比记录（spec 007）

本文件只记录**真机/模拟器实测**数据。未实测的格子一律保持 `待真机`，不得凭合成测试或估算填数（宪章 IV）。

- 设备/环境：雷电模拟器（x86）、720×1280，ADB screencap；具体机器规格与录制日期在实测时补填。
- 命令（仓库根目录）：
  - `uv run python scripts/benchmark_capture.py --channel screencap --frames 100`
  - `uv run python scripts/benchmark_capture.py --channel screencap --frames 100 --contention`
  - `uv run python scripts/benchmark_capture.py --channel screencap --frames 60 --detect`（静止页）
  - 动态组：在采样期间手动切换页面/呼出弹窗，再跑一次 `--detect`。
  - minicap（M0 已接入）：`uv run python scripts/benchmark_capture.py --channel minicap --serial emulator-5554 --adb-path D:/software/LDPlayer9/adb.exe --frames 300 --port 17170 --json`
  - scrcpy 为官方 exe 人工实测（Python 集成受阻，见 §1.1 选型结论）。

## 1. 截图通道延迟（SC-002 依据）

| 通道 | 状态 | p50 (ms) | p95 (ms) | max (ms) | 估算 fps | 录制日期/机器 |
|---|---|---|---|---|---|---|
| screencap（改造前基线，5554，手动 6 次） | 已实测 | ~630 | — | 830 | ~1.5 | 2026-09-23 / 雷电 5554 |
| screencap（改造前基线，5556，手动 6 次） | 已实测 | ~500 | — | 560 | ~2.0 | 2026-09-23 / 雷电 5556 |
| screencap + OnDemandFrameSource（L1） | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 | 待真机 |
| minicap（L2，5554，frames 300） | 已实测 | 15.74 | 32.06 | 72.65 | 56.5 | 2026-09-23 23:56 / 雷电 5554 |
| minicap（L2，5556，frames 300） | 已实测 | 17.30 | 34.61 | 36.85 | 46.3 | 2026-09-23 23:56 / 雷电 5556 |
| scrcpy（L2，5554，官方 exe 15s） | 已实测落选 | — | — | — | 36–58（波动，约 46，有跳帧） | 2026-09-23 / 雷电 5554 |

> screencap 挂起口径：ADB 子进程单次 timeout=15s、截图层静默重试 3 次，一次截图墙钟最坏可达 16–46s（见 device.py），稳态延迟如上。
> minicap 解码：两台均 300/300 成功、断流(>1s)=0；JPEG p50 5554=211KB、5556=79KB（画面复杂度不同）。

## 1.1 阶段二帧流选型结论（M0，2026-09-23）

**选型：minicap。** 两台雷电（Android 9 / SDK28 / x86_64 / 720×1280）实测：

| 维度 | minicap（Airtest 预编译，MY fork） | scrcpy v4.1 |
|---|---|---|
| 实测帧率 | 46–56 fps，稳定 | 36–58 fps，波动、有跳帧 |
| 帧间隔 P95 / max | 32–35ms / 37–73ms | 未逐帧统计（窗口 FPS 口径） |
| 输出格式 | **JPEG，cv2.imdecode 直接解码，零新依赖** | H.264，需解码器 |
| Python 集成成本 | 单 socket；二进制已入库 `assets/runtime/minicap/x86_64/`（minicap 894KB + minicap.so 27KB） | 双 socket（视频+控制）；py-scrcpy-client 钉 `av<10`，Windows+Py3.12 无预编译 wheel、源码构建失败；需另接 ffmpeg/PyAV |
| 部署 | push 2 文件、chmod，启动 <2s | push scrcpy-server 734KB，需管理解码 |
| 断流/解码失败 | 0 / 0（300 帧×2 台） | 有 frames skipped |

**结论**：两者端到端延迟同量级（17–73ms，远超 SC-002 的 P95≤500ms / 阶段二 <100ms 目标），但 minicap 在雷电上更稳定、输出 JPEG 可直接复用现有 OpenCV、零新增原生依赖、部署最简，故选 minicap。**screencap 永久保留为自动降级兜底**（research D12 契约）；scrcpy 不入库，仅保留本次实测记录。触控 minitouch 不在阶段二范围。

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

## 6. 常驻帧流 30 分钟长稳与帧龄看门狗（M5，2026-09-24）

长稳脚本 `scripts/longrun_stream.py`（生产 `StreamFrameSource`，只读不点击），连续 1800s。

### 6.1 修复前首跑（暴露静默卡死）

| 指标 | 数值 |
|---|---|
| 时长 / 有效 fps | 1800s / 43.4 |
| 收帧 / 坏帧 / 重连 / 降级 | 78061 / 0 / 0 / 0 |
| 帧间隔 p50 / p95 / max | 16 / 32 / 125 ms |
| **收尾最后帧龄** | **431109ms（约 7.2 分钟无新帧）** |
| 收尾 state / 进程退出 | 假报 healthy / close exit=1、残留 2 个 forward |

**缺陷**：帧流在结尾静默停推（minicap/forward 停帧但 TCP 未断），接收线程阻塞在 recv、`socket.timeout` 分支只 `continue` 不查帧龄 → 不重连、state 假 healthy；`frame_timing` 因无新帧不产生间隔而漏报；close 遇 adb 假死在清理时抛错、forward 残留。

### 6.2 修复（帧龄看门狗 + 清理健壮）

- recv 超时分支检查帧龄：稳态 >3s 无帧（`_STALE_FRAME_SECONDS`）、首帧 >15s 宽限（`_FIRST_FRAME_GRACE_SECONDS`）即判定卡死，主动 tear down 重连（重启 minicap+forward）。
- `frame_timing` 计入"在途无帧期"（now − 最后好帧），静默卡死即时可见（`current_age_s`/`gaps`）。
- close 先 shutdown socket 立即唤醒 recv；cleanup 每步独立吞异常、短超时 `_safe_adb`，绝不抛、forward 必清。
- 新增 5 单测（看门狗首帧/稳态/预算内健康、在途 gap、cleanup 吞 adb 异常）。

### 6.3 修复后长稳（第三次，干净通过）

| 指标 | 数值 |
|---|---|
| 时长 / 有效 fps | 1800s / 59.0 |
| 收帧 / 坏帧 / 重连 / 降级 | 106281 / 0 / 0 / 0 |
| 帧间隔 p50 / p95 / max | 16 / 31 / 437 ms |
| 卡顿(>1s) / 无更新时长 / 断流率 | 0 / 0s / 0.0 |
| 收尾最后帧龄 / state / 退出码 | 0ms / healthy / 0 |

> 第二次长稳因模拟器 5554 在运行中 adbd 卡死（设备 offline、端口仍监听但 adb 握手失败，主机端 kill/start-server 无效，经 `ldconsole reboot --index 0` 恢复）致 0 收帧——属模拟器/设备环境掉线，非帧流代码问题。帧流在设备 offline 时持续重连（63 次）、close 干净 exit=0（对比修复前 exit=1，验证清理修复）。设备恢复后第三次长稳全程健康、收尾帧龄 0。
