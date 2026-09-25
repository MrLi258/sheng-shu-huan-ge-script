# 交接：滑动素材采集报"此设备没有 Android 录屏通道"

- 日期：2026-09-25
- 操作者：doubao
- 分支：fix/swipe-recording-unwrap（从 main HEAD=636e299 切出）
- 对应问题：滑动素材采集页点"测试滑动"，右侧分段记录在"滑动"步报"此设备没有 Android 录屏通道"，滑动未执行、终点触摸未开启

## 本次目标

定位并修复滑动素材采集无法启动录屏的问题（设备 emulator-5556，参数 122,1131 → 569,1127，200ms）。

## 根因

- 滑动测试的录屏由 `AdbRecording`（workbench/swipes.py）负责：它用 Android `screenrecord --output-format=h264` 经 `exec-out` 输出、本机 FFmpeg 实时解码成 JPEG 帧。
- `AdbRecording.__init__` 原代码只把传入设备**解包一层**：`self.device = getattr(device, 'device', device)`，然后检查 `hasattr(self.device, 'adb_path')`。
- spec008 之前设备链是 `SynchronizedDevice(AdbDevice)`，解一层正好到 AdbDevice（有 adb_path）。
- **spec008 引入 FastTouchDevice 后，设备链变为 `SynchronizedDevice(FastTouchDevice(AdbDevice))`**：解一层停在 FastTouchDevice，而 FastTouchDevice（device.py:193）只持有 `.device`、**不暴露 `adb_path`/`serial`，也没有 `__getattr__` 透传** → `hasattr(...)` 为 False → 误报"此设备没有 Android 录屏通道"。
- 与设备是否真的支持 screenrecord、FFmpeg 是否安装无关（错误在更早的 adb_path 检测就抛出了）。

## 已完成

- 循环解包定位底层 ADB 设备（提交 SHA：7ee2a48，src/shengshu_bot/workbench/swipes.py）
  ```python
  current = getattr(device, 'device', device)
  while not hasattr(current, 'adb_path') and hasattr(current, 'device'):
      current = current.device
  self.device = current
  if not hasattr(self.device, 'adb_path'):
      raise ValueError('此设备没有 Android 录屏通道')
  ```
  穿透所有仅持有 `.device` 的装饰器，找到真正持有 adb_path 的设备；未来再加装饰层也不会坏。
- 回归测试（同提交，tests/test_swipes.py）：
  - `test_adb_recording_unwraps_nested_device_decorators`：两层装饰器包裹，断言 `.device` 是底层 ADB 设备
  - `test_adb_recording_raises_without_adb_channel`：无 adb_path/无 .device 的裸对象仍报"没有 Android 录屏通道"

## 验证状态

- 后端 pytest：**全绿 589 项**（在旧工作台于 1418 运行的情况下跑全量，本次也稳定通过）
  - test_swipes.py 42 项（原 40 + 新增 2）
- 前端 build / vitest：未改前端，无需 build
- **真机验证：未验证（如实标注）**
  - 当前有一个修复前启动的旧工作台在 127.0.0.1:1418 运行（疑似在跑多账号任务，且其 token 与 logs/.workbench_token 不一致、返回 401），未停它；旧实例不含本次修复。
  - 需重启工作台加载新代码后，在"滑动素材采集"页点"测试滑动"，确认：不再报录屏通道错误、能收到实时画面帧、滑动与终点触摸正常执行。
  - 真机验收单台串行，需等设备/工作台空闲时做。

## 未完成与下一步（按优先级）

1. **真机验证**：用户停掉 1418 旧实例 → 重启工作台（加载本分支）→ 点"测试滑动"确认能出帧；或由用户在方便时让我代验。
2. 验证通过后，推送 fix/swipe-recording-unwrap 并开 MR 到 main（MR 准入：pytest 589 全绿、handoff 已更新、未改前端无需 build）。
3. 另有并行分支 fix/doc-catalog-cache（工作台前端加载缓存优化，3 提交，pytest 587 全绿）也尚未推送/开 MR，两个分支相互独立。

## 决策记录

- **治本选"AdbRecording 循环解包"而非"让 FastTouchDevice 透传 adb_path"**：录屏只需底层 adb_path+serial 直接起命令；循环解包不依赖每个装饰器是否记得透传属性，对未来新增装饰层健壮，改动也最小（仅 swipes.py）。
- 未采用新开独立帧源（如 minicap）做滑动采集：滑动测试本就刻意用独立 screenrecord 通道并行录制、不与触控/截图互相阻塞，设计合理，无需改架构。

## 给下一个 agent 的注意事项

- 设备装饰器层：`SynchronizedDevice(FastTouchDevice(AdbDevice))`。任何需要"底层 adb 能力（adb_path/serial）"的代码，都应循环解包或在装饰器上显式透传，**不要假设只隔一层**。
- Edit 工具要求文件被单次 Read 完整覆盖；swipes.py（~472 行）可单次读全后直接 Edit，server.py（~1650 行）则需临时 Python 脚本替换。
- 工作区有大量用户在制品（assets/interrupts、assets/tasks、web 等），本次已严格只 add swipes.py、test_swipes.py；后续提交继续只 add 目标文件，勿碰在制品。
- 1418 旧工作台及其 token 状态：若要复用先确认其有效 token；最稳妥是停掉后重启新实例。
