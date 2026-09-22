# 交接：ADB 截图超时有限重试 + 异常消息二进制净化

- 日期：2026-09-22
- 分支：`feat/popup-realtime`（spec 007 弹窗近实时检测；本修复属设备层韧性，可视作 US4 设备级补充）
- 状态：后端测试全绿（485 → **491 passed**，新增 6 个设备用例）；**未真机验证**（等待用户在雷电 emulator-5556 复现/观察）
- 上一份交接：`2026-09-22-us3-frame-diff-idle-gating.md`

## 背景（真机日志 2026-09-22 22:19）

任务 `draw-reward-from-email` 运行中，`adb -s emulator-5556 exec-out screencap -p` **15 秒超时**（`subprocess.TimeoutExpired`），异常一路冒泡导致自动化硬停止。同时异常消息把约 8KB 的部分 PNG 字节 `decode(errors='replace')` 后拼进日志，形成大段乱码（`logs/shengshu-bot.log`）。

根因在 `src/shengshu_bot/device.py`：

1. `AdbDevice.command()` 在 `binary=True`（截图）通道，把超时异常携带的 `.stdout`（图像字节）当文本解码并取尾部 2048 字符拼进 `DeviceError`。
2. `AdbDevice.screenshot()` 一次超时/坏帧即抛错，没有重试；而截图是幂等只读操作，瞬时 ADB 卡顿本可自愈。

> 说明：同次真机日志中 `equipment-inventory-full-notice` 的 OCR 点击（"前往整理"被领取飘字遮挡、置信度 0.788<0.8、节点无 retry）属于**弹窗处理工作流**问题，由用户自行在工作流修正，不在本次代码范围。

## 改动（仅 `src/shengshu_bot/device.py`）

1. **异常消息净化**：新增模块函数 `_human_output(detail)`。
   - bytes 先尝试 UTF-8 严格解码，失败即判定为二进制，只返回 `<N bytes 非文本输出已省略>`，绝不解码成替换字符。
   - 解码后可打印字符占比 <90% 同样按非文本省略；正常文本 stderr 保留尾部 500 字符。
   - `command()` 在 binary 通道**只取 `stderr`（adb 文本错误），不再取 `stdout`（图像）**；文本通道维持 stderr 优先、stdout 兜底。异常前缀 `ADB command failed for ...` 保留（`tests/test_swipes.py` 依赖）。
2. **截图有限重试**：
   - 新增常量 `SCREENSHOT_MAX_ATTEMPTS=3`、`SCREENSHOT_RETRY_BACKOFF_SECONDS=0.5`。
   - `screenshot()` 对「命令失败/超时（DeviceError）」与「坏帧（imdecode 返回 None）」做最多 3 次尝试，线性退避（0.5s、1.0s）；`__init__` 暴露 `screenshot_max_attempts` / `retry_backoff` / `sleep`（后两者便于测试与后续调参）。
   - **只有截图（幂等只读）重试；tap/swipe/input_text/start_app 等写操作失败立即抛出，绝不自动重试**（避免重复点击/输入）。
   - 重试发生在 `AdbDevice` 内层，`SynchronizedDevice` 串行锁、`FakeDevice`、帧源 `OnDemandFrameSource` 均透明受益，无需改动。

## 行为变化与代价

- 瞬时截图卡顿（最常见）：0.5~1s 内自愈，不再停机。
- 设备真死/模拟器卡死：单次 `screenshot()` 最坏耗时约 `3×15s 超时 + 1.5s 退避 ≈ 46.5s`（期间持有设备锁，与"串行化、卡死时本就无法操作其他设备动作"的现状一致），之后抛出**干净**的 `截图连续 3 次失败: ... timed out after 15 seconds`，日志不再有图像乱码。
- 重试次数/退避暂为模块常量（遵循项目"先常量、benchmark 后再决定是否进 config"的约定）。
- 这只是 L1 韧性兜底；**截图通道本身的根治（不再依赖单次 `adb screencap`）是 US5 的常驻帧流（minicap/scrcpy）**。

## 测试

- 新增 `tests/test_device.py` 6 例：binary 超时消息不含 PNG/替换字符且长度受限；文本通道保留可读 stderr；截图前两次超时第三次成功（断言尝试 3 次、退避 2 次）；坏帧后重试成功；重试用尽抛干净错误（3 次）；tap 失败不重试（仅 1 次）。
- 全量 `uv run pytest`：**491 passed**。

## 提交范围（重要）

本次 fix 仅提交：`src/shengshu_bot/device.py`、`tests/test_device.py`、本交接文档。
工作区内以下为**用户在制品，未纳入、未改动**，由用户自行处理/提交：
- `assets/interrupts/equipment-inventory-full-notice/**`（工作流修正 + 新补 `anchors/` gate 图）
- `assets/tasks/draw-reward-from-email/task*.{yaml,json}`
- `assets/tasks/character-equ-sort/`（untracked 新任务）

## 下一步 / 待办

- [ ] 真机观察截图超时是否复现；若频繁，优先推进 US5 常驻帧流而非加大重试。
- [ ] 用户补齐 equipment-inventory-full-notice / inventory-full-notice / knowledge-answer 的 gate 图后，将其加入 `tests/test_recognizer_pipeline.py` 的 `REAL_TWO_STAGE_POPUPS` 并回填 tasks.md T027。
- [ ] US4（PopupHealth/熔断、monitor 异常不自杀、逐弹窗 OCR 隔离）→ US5（帧源契约 + StreamFrameSource）→ US6（指标面板）。
