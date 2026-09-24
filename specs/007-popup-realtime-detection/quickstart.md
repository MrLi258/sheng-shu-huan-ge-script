# Quickstart / 验证指南：弹窗近实时检测与动作前门禁（阶段一）

**Date**: 2026-09-22 | **Feature**: 007-popup-realtime-detection

本指南给出阶段一"可运行、可验收"的验证路径：先合成测试（无设备、合并门槛），再 benchmark 取数，最后真机场景确认。命令均在仓库根目录执行。

## 1. 前置环境

```powershell
uv sync --extra dev --extra ocr --extra workbench
adb devices   # 真机验证前：雷电实例在线（仅第 3/4 节需要）
```

## 2. 合成验证（FakeDevice，无需设备）

### 2.1 全量回归（合并门槛，必须全绿）

```powershell
uv run pytest -p no:cacheprovider
```

预期：基线 330 个测试全部通过 + 本期新增测试全绿。

### 2.2 本期新增测试文件与场景

| 测试文件 | 覆盖契约 | 关键断言 |
|---|---|---|
| tests/test_frame_source.py | C1 | latest 帧龄内复用同 revision、超龄 capture；首帧不返回 None；截图失败不自增 revision；stats 计数守恒 |
| tests/test_frame_differ.py | data-model §4 | 静止两帧 is_idle=True；局部贴入弹窗后对应 region_changed=True、其余格不变；首帧非静止 |
| tests/test_pixel_gate.py | D4/C2 | 模板贴入时探针 passes=True、纯色底 False；小模板退化不报错；27 弹窗探针全量构建耗时在预算内 |
| tests/test_recognizer_pipeline.py | C2 | 静止帧 template_matches=0、ocr_runs=0；OCR 弹窗前置模板不中时 ocr_service 零调用；all/any 聚合与排序与改造前一致（黄金用例） |
| tests/test_recognizer_isolation.py | C2/§7 | 单弹窗 OCR 抛异常：其余弹窗仍 100% 检出、detect 不外抛；连续 5 次后熔断、30s（注入 clock）后自动恢复；事件与健康状态正确 |
| tests/test_template_cache.py | C4 | 二次匹配零 imread（mock/patch 断言）；覆写模板文件后 mtime 失效自动重读；invalidate 全清 |
| tests/test_popup_action_gate.py | C3/SC-001 | 100 次参数化：动作节点前随机注入弹窗帧 → FakeDevice.actions 中错误点击 = 0；fast 模式 ocr_runs=0；fast 超预算时放行且 budget_exceeded=True；DRY_RUN 不触发处理动作；CONFIRM 顺序为确认后再门禁 |
| tests/test_monitor_shared_frame.py | C1/D2 | 工作线程刚 capture 时 monitor 零设备调用取到同 revision；工作线程长睡眠时 monitor 超龄自取；monitor 不再因单弹窗异常退出（线程存活断言） |

### 2.3 SC-001 注入试验说明

用 FakeDevice 的 screens 序列构造：正常步骤帧 → 在第 N 个动作前插入弹窗帧 → 弹窗处理工作流帧（关闭后恢复）。100 组随机化（插入位置/弹窗 ID/停留帧数），断言：
- 弹窗帧存活期间 `device.actions` 里不存在落在任务按钮上的 tap/swipe；
- 弹窗处理工作流被调用且其关闭动作被执行；
- 处理完成后原任务节点重新定位并成功（允许重试，不允许错误坐标动作）。

## 3. 截图通道与延迟 benchmark（需真机/模拟器）

```powershell
# 雷电启动、游戏停在一个静止页面（建议主城）
uv run python scripts/benchmark_capture.py --channel screencap --frames 100
uv run python scripts/benchmark_capture.py --channel screencap --frames 100 --contention
```

输出（落盘到 logs/ 或直接打印，含时间戳）：
- 单次 screencap p50/p95/max、估算帧率；
- `--contention`：模拟工作线程持锁动作时，监测线程取帧延迟分布（改造前基线 vs FrameSource 复用率）；
- 检测侧：静止帧单轮 detect 耗时与 template/OCR 调用数、动态帧（手动切换页面）单轮耗时。

判据（对照 spec SC）：
- 静止画面 ocr_runs=0、单轮耗时下降 ≥90%（SC-003）；
- 27 弹窗动态帧单轮检测 + 取帧 P95 ≤ 500ms（SC-002，L1 口径）；
- 数据记录到 handoff，作为是否启动阶段二（minicap/scrcpy）的依据。

## 4. 真机场景确认（execute 授权，用户在场）

1. `uv run shengshu-bot workbench` 启动工作台，选一个含 A→G 多步骤的主线任务，execute 模式。
2. 在步骤 B/C 之间手动呼出已知弹窗（如背包满、活动公告），各重复 ≥10 次：
   - 弹窗出现后，任务不继续盲点；事件流出现 popup-action-gated 或 popup-detected → popup-started；
   - 弹窗被既有工作流关闭，任务从正确节点继续。
3. 业务长等待场景（任务睡眠/加载）呼出弹窗：monitor 自取帧发现并处理（FR-004）。
4. 制造一个坏锚点（临时改名一个模板文件）：其余弹窗照常检测，事件出现 popup-detect-error/popup-circuit-open，监测线程不死亡、自动化不全局阻断；恢复文件后 popup-recovered。
5. 真机结果（成功/失败、录屏或日志路径）如实写入 handoff；未验证项不得标记通过（宪章 IV）。

## 5. OCR 弹窗粗筛模板采集清单（D6 数据层）

下列 6 个弹窗需要在 OCR 锚点前补一个模板锚点（弹窗内稳定图标/标题/底板角标，避免选文字区）：

- auction-notice
- elf-equipment-full-notice
- equipment-inventory-full-notice
- inventory-full-notice
- knowledge-answer
- star-core-full-notice

流程：先核对各弹窗现有 `anchors/ states/ actions/` 素材能否直接复用；不能复用的，真机呼出弹窗后用工作台素材采集功能截取小而稳定的区域（建议 ≤160×80、带高对比边角），放入对应 `assets/interrupts/<id>/anchors/`，在 interrupt.yaml 的 anchors 列表中置于 OCR 锚点之前（保持 anchor_mode: all），并补一条"模板不中不触发 OCR"的合成测试。

## 6. 完成定义（对照 spec 成功标准）

- SC-001：§2.3 100 次注入 0 错误动作；
- SC-002/003/004：§3 benchmark 数据达标；
- SC-005：pytest 全绿、新增 P1 测试齐备；
- SC-006：§2 隔离/熔断/恢复测试 + §4-4 真机确认；
- SC-007：阶段二实现时补充两帧源一致性测试（本期只保证接口与 FakeDevice 下的可替换性，测试先行写出 skip 标记亦可）。
