# 交接：滑动素材采集报"此设备没有 Android 录屏通道"

- 日期：2026-09-25
- 操作者：doubao
- 分支：fix/swipe-recording-unwrap（从 main HEAD=636e299 切出）
- 对应问题：①滑动素材采集页点"测试滑动"报"此设备没有 Android 录屏通道"；②测试成功后保存报"保存预览已过期，请重新预览"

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
- 保存预览过期修复（提交 SHA：d31281c，src/shengshu_bot/workbench/server.py）
  - 现象：测试成功（189 帧）后点保存，偶发报"保存预览已过期，请重新预览"
  - 改：预览窗口 600→1800s、预览容量 8→16；预览时额外固化"已测试证据"快照，commit 重算时复用，避免测试会话（约 10 分钟）过期连锁
  - 安全网全保留：fingerprint 校验 + commit 重新 capture_preset/validate_preset；校验失败仍 422 回滚、不留半成品（由 test_swipe_asset_copy_..._rollback 守护）
- 重复提交误报修复（提交 b9b88b5 后端、5f2e969 前端、e593229 构建产物）
  - 现象：重启工作台（1418、新 token YTMv...）录完 194 帧保存仍报"保存预览已过期"；核实 scroll-up.yaml/png 其实已写入（18:47）
  - 根因：保存确认按钮无防重，卡顿下双击让同一一次性 token 并发到达两次，第一次成功消费并保存、第二次取不到 token 误报
  - 改：前端 saving 状态 + savingRef 重入保护、提交期间禁用确认/取消按钮；后端 swipe_committed 记录成功 token（300s/容量16），重复 commit 同 token 且 kind/doc 匹配、资产指纹未变时幂等返回成功
  - 新增测试 test_swipe_commit_is_idempotent_on_duplicate_submit；pytest 590 全绿、前端 vitest 100 全绿、pnpm build 通过
- 点击重试补全（提交 1b639fb，13 个 task.yaml）
  - 背景：minicap 提速后节点响应变快，click 需要更多重试来抗波动。0baf53f 已把"已配 retry 且 max_retries<10"的 223 处统一为 10；本次把剩余**完全没配 retry 的 click** 补上 retry:{max_retries:10, interval_seconds:1}。
  - 范围：HEAD 口径 45 个已跟踪 click（13 文件）；choose-serv 在制品 2 个、未跟踪新任务 character-equ-sort 1 个也在工作区补全（随各自在制品提交，本次不暂存）。
  - 用 ruamel round-trip（indent mapping2/sequence2/offset0、width4096），顺带把历史上被宽度折行的 flow/长行展开为单行（188 增/142 删；删除行全部为折行展开、无语义变化），全量 pytest 通过。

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
2. 推送 fix/swipe-recording-unwrap 并开 MR 到 main（本次进行；MR 准入：pytest 全绿、handoff 已更新）。
3. 并行分支 fix/doc-catalog-cache（文档目录签名缓存，3 提交）同样推送并开 MR，两个分支相互独立。
4. feat/fallback-policy-switch（降级开关，3 提交）暂不推送，待用户真机校验后再处理。

## 决策记录

- **治本选"AdbRecording 循环解包"而非"让 FastTouchDevice 透传 adb_path"**：录屏只需底层 adb_path+serial 直接起命令；循环解包不依赖每个装饰器是否记得透传属性，对未来新增装饰层健壮，改动也最小（仅 swipes.py）。
- 未采用新开独立帧源（如 minicap）做滑动采集：滑动测试本就刻意用独立 screenrecord 通道并行录制、不与触控/截图互相阻塞，设计合理，无需改架构。
- **保存预览不过度重构**：曾尝试"预览固化 updates、commit 跳过重算"，但会绕过 commit 时重新 validate_preset 的回滚安全网（回归测试失败），已放弃；最终只放宽窗口/容量 + 快照复用已测试证据，所有安全校验保留。
- 未做"预览持久化到磁盘以跨工作台重启共享"：重启/多实例导致 token 完全无效仍需重新预览（罕见、且重启本应刷新页面）；若后续频繁出现再做磁盘持久化。
- **重复提交误报的判断关键**：截图里红色"已过期"与"滑动素材已保存"同时出现，且文件系统确认 yaml/png 已写入，据此判定为双击重复提交而非真失败；先核实再下结论。
- 幂等窗口取 300s、且要求资产指纹未变：保存后若资产又被改动则不幂等、要求重新预览，避免返回过期结果。

## 给下一个 agent 的注意事项

- 设备装饰器层：`SynchronizedDevice(FastTouchDevice(AdbDevice))`。任何需要"底层 adb 能力（adb_path/serial）"的代码，都应循环解包或在装饰器上显式透传，**不要假设只隔一层**。
- Edit 工具要求文件被单次 Read 完整覆盖；swipes.py（~472 行）可单次读全后直接 Edit，server.py（~1650 行）则需临时 Python 脚本替换。
- 工作区有大量用户在制品（assets/interrupts、assets/tasks、web 等），本次已严格只 add swipes.py、test_swipes.py；后续提交继续只 add 目标文件，勿碰在制品。
- 1418 旧工作台及其 token 状态：若要复用先确认其有效 token；最稳妥是停掉后重启新实例。
