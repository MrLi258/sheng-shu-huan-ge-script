# 交接：spec 007 US5 常驻帧流 M5 真机回归 + 帧龄看门狗修复

- 日期：2026-09-24
- 操作者：doubao
- 分支：feat/popup-realtime
- 对应 spec / issue：spec 007 弹窗近实时检测，US5（画面获取方式可替换）/ M5 真机回归

## 本次目标

对提前实施的阶段二常驻帧流（minicap `StreamFrameSource`）做 M5 真机回归。真机游戏内业务弹窗不可人为控制，用户确认改用不依赖弹窗的组合：②30 分钟长稳 + ③断连恢复 + ⑤事件可观测 + 真实素材回放测试。长稳首跑抓到一个短测无法发现的真实缺陷（帧流静默卡死），据此补帧龄看门狗与 close 健壮性修复。

## 已完成

- **M5③ 断连恢复（emulator-5556，通过）**：`scripts/recovery_stream.py`，主动 `pkill minicap` 模拟进程崩溃 → 1s 内进入 reconnecting，重连等待期间 `capture()` 自动降级 screencap 兜底不抛（fallback 0→1），约 4s 自动重连恢复 healthy（reconnects=1），恢复后帧数继续增长。
- **M5⑤ 可观测（通过）**：帧源事件链完整 `stream-connected → stream-reconnecting(error=minicap 连接关闭,attempt=1) → frame-fallback(reason=stream_unavailable) → stream-connected`。
- **真实素材回放测试（通过）**：`tests/test_nested_popups.py::test_nrd_recipe_replay_real_assets`，用 normal-readpacket-draw 真实锚点/按钮/关闭图构造 A(弹窗在场)→B(界面切换、close 出现)→C(关闭) 帧序列，验证每个节点成功条件按预期翻转，配方（阈值/region/条件）自洽。
- **M5② 长稳（三次，第三次干净通过）**，脚本 `scripts/longrun_stream.py`：
  - 第一次（修复前）：暴露帧流结尾静默卡死（见下"缺陷与修复"）。
  - 第二次：模拟器 5554 运行中 adbd 卡死、设备 offline（端口仍监听但握手失败，主机端 kill/start-server 无效），经 `ldconsole reboot --index 0` 恢复；属环境掉线、非代码问题。
  - 第三次（修复后）：**1800s 全程 healthy，59.0fps、106281 帧、0 坏帧/重连/降级，帧间隔 p50 16/p95 31/max 437ms，0 卡顿、断流率 0，收尾帧龄 0ms，进程 exit=0**。
- **缺陷与修复（本次提交主体，`src/shengshu_bot/frame.py`）**：
  - 缺陷：第一次长稳中帧流于结尾静默停推（minicap/forward 停帧但 TCP 未断），接收线程阻塞在 recv，`socket.timeout` 分支只 `continue` 不查帧龄 → 不重连、state 假 healthy（收尾帧龄 431s）；`frame_timing` 因无新帧不产生间隔而漏报；close 遇 adb 假死在清理时抛错（exit=1）、残留 2 个 forward。
  - 修复：① recv 超时分支检查帧龄——稳态 >3s（`_STALE_FRAME_SECONDS`）、首帧 >15s 宽限（`_FIRST_FRAME_GRACE_SECONDS`）即判定卡死，主动 tear down 重连；② `frame_timing` 计入"在途无帧期"（current_age_s），静默卡死即时可见；③ close 先 `shutdown(SHUT_RDWR)` 立即唤醒阻塞 recv，`_cleanup_connection` 每步独立吞异常、短超时 `_safe_adb`（8s），绝不抛、forward 必清。
  - 新增 5 单测（`tests/test_stream_frame_source.py`：看门狗首帧/稳态/预算内健康、在途 gap、cleanup 吞 adb 异常）。

## 验证状态

- 后端 pytest：**534 passed**（107.94s），全绿。
- 前端 build / vitest：本次**未改前端源码**（web/package.json、pnpm-lock.yaml 是用户在制品，未提交），无需 `pnpm build`。
- 真机验证（两台雷电，Android 9 / SDK28 / x86_64 / 720×1280）：
  - 已验证：常驻帧流长稳（5554 第三次 30 分钟全程健康）、进程崩溃断连自愈（5556）、帧源事件可观测、真实素材回放、close 清理无残留。
  - **未验证（如实标注）**：真机游戏内 execute 模式业务弹窗自动点击回归——业务弹窗（红包堆叠+嵌套）不可人为控制、无法稳定复现，已用上述替代组合覆盖；待后续自然出现弹窗时机会性验证。

## 未完成与下一步（按优先级）

1. **T044 MR**：本次 M5 提交后，按准入清单（pytest 全绿 + handoff + 素材随 MR）推 Gitee 创建 MR 到 main。
2. 真机自然弹窗业务回归（机会性）：用户日常挂机时观察日志，确认 normal-readpacket-draw 等不再"已关闭却超时"。
3. 阶段三触控 minitouch（research D12，当前不在范围）。
4. `notice` 全屏锚点收紧为局部 region（benchmark §5 风险项）；为 equipment-inventory-full-notice、inventory-full-notice、knowledge-answer 采非文字 gate 图。

## 决策记录

- 帧龄阈值：稳态 3s（正常帧间隔 p95≈32ms、max≈437ms，3s 极宽松、不误伤），首帧宽限 15s（部署/首帧慢）。
- 设备 offline 属环境故障：帧流持续重连（63 次）为正确行为；此时 screencap 兜底同样失败，无法取帧即应 fail-closed，不伪造画面。
- 模拟器 adbd 半挂（端口在、握手失败、adb 重启无效）→ 用雷电 `ldconsole reboot --index <n>` 恢复（5554=index0、5556=index1）。
- 选型沿用 M0 结论：minicap（JPEG 零新依赖、雷电上稳定），screencap 永久保留为降级兜底，scrcpy 落选不入库。

## 给下一个 agent 的注意事项

- **工作区在制品（用户所有，严禁 add/改/提交）**：20+ `assets/interrupts/*/interrupt.yaml|workflows.yaml|workflow.workflow.json`（含 normal-readpacket-draw）、`assets/tasks/`（character-equ-sort 新任务、choose-serv、sort-inventory、input-login、draw-reward-from-email、boss-cross-nation-boss-elf）、`web/package.json`、`pnpm-lock.yaml`、各 anchors/actions/states/ocr 新增图、`_scan.py`、`_scan.txt`。提交时严格只 add 本次 M5 文件。
- `specs/007-popup-realtime-detection/longrun-5554.stderr.log` 为临时进度日志（*.log 不入库），可删；`longrun-5554.json` 是最终长稳证据、随本次提交。
- adb 不在 PATH：用 `D:/software/LDPlayer9/adb.exe`；两台设备必须 `-s` 指定；forward 命令在多设备下也要带 `-s`。
- 单台真机 ADB/端口单例，真机验收串行；长稳只读不点击，期间用户可正常操作模拟器画面。
