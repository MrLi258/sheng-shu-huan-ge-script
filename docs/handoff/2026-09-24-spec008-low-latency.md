# 交接：spec008 低延迟执行（常驻触控 + 更快条件等待）

- 日期：2026-09-24
- 操作者：doubao
- 分支：feat/008-low-latency（从 perf/action-gate-frame-reuse 切出，含 F2 commit 8285631）
- 对应 spec：specs/008-low-latency-execution

## 本次目标

在稳定性已可接受的前提下，解决"动作之间间隔大、执行效率低"。完成 spec008：US1 常驻触控注入、US2 wait-until 更快响应；并把规格文档对齐到实际采用的 MaaTouch 方案。

## 已完成

- US1 常驻触控（提交 SHA：88d6805，改动：src/shengshu_bot/touch.py、device.py、config.py、cli.py、config/config.example.yaml、assets/runtime/maatouch/maatouch、scripts/verify_touch.py、tests/test_touch_backend.py、tests/test_fast_touch_device.py）
  - MaaTouch 经 app_process 常驻、stdin/stdout 通信、看门狗重连
  - FastTouchDevice 三分支：成功 / TouchUnavailable 回退 / TouchInjectionError 上抛
  - touch_source 开关默认 adb，启动失败自动降级
- US2 wait-until 默认轮询 0.5→0.2s（同 88d6805，descriptors.py）
- 文档对齐与效率报告（提交 SHA：cdf2b32，specs/008/* 与 docs/performance-tuning.md）
- 真实 config/config.yaml 已设 frame_source=stream + touch_source=maatouch（不入库）
- 多账号/生命周期帧流修复（提交 SHA：583b910，cli.py、workbench/account_daemon.py、daemon.py、runs.py）
  - account_daemon 启动时按 config 预建帧源、stop() 关闭；此前多账号被 _with_popup_handler 兜底为纯 on-demand，帧流不生效
  - 新增 bind_device_events，触控状态/回退/不确定事件接入事件通道（daemon/account_daemon/lifecycle 均补绑）
- 只读运行时健康端点（提交 SHA：fff2d20，workbench/runtime_health.py、server.py、tests/test_runtime_health.py）
  - GET /api/v1/runtime/health 汇总活跃运行时帧源（state/实时帧龄/取帧分位/重连/坏帧/降级）与触控（state/command/fallback/uncertain/reconnect），纯只读、不注入动作
- 长稳采样脚本（提交 SHA：44413ed，scripts/monitor_runtime_health.py，支持单次/--watch 循环 + 汇总）

## 验证状态

- 后端 pytest：**全绿 583 项**（含触控 17 + 健康端点 7），无回归
- 前端 build / vitest：本次未改前端，未跑（无需 build）
- 真机验证（emulator-5556，720×1280，Android9/x86_64）：
  - handshake：部署+握手 healthy，cap=(10 contacts,720,1280,255)
  - actions：合成界面空白点 tap 主机侧 0.03ms、swipe 0.05ms，截图复核无副作用
  - fallback / uncertain：回退 inner 恰好 1 次（pass）/ 异常上抛 inner 0 次（pass）
  - **30 分钟长稳（00:08–00:35，10 采样）：通过**
    - 帧龄全程 0–47ms（P95 39.8）、取帧 P95 ≤35ms，持续毫秒级、无劣化
    - 帧源 0 重连、0 降级；1 个坏帧（单 JPEG 损坏、被跳过、不影响取帧，之后未再出现）
    - 触控 111 个命令全部走 MaaTouch，0 回退、0 不确定、0 重连
- **未验证项（如实标注）**：看门狗真机"进程被杀→自动重连"未专门触发（代码已实现）

## 未完成与下一步（按优先级）

1. **推送 feat/008-low-latency 并创建 MR 到 main**（长稳已通过；MR 准入：pytest 583 全绿、handoff 已更新、未改前端无需 build）
2. 工作流侧效率优化（见 docs/performance-tuning.md）：F4 yaml 微调；L1 boss ~200s 盲等、L2 daily-star-core、L3 friendship-flower 改条件等待
3. 更后续：L4 帧差接入识别调度 + 匹配金字塔；L5 预测性等待 / expected_animation_ms

## 决策记录

- **触控选 MaaTouch 而非原生 minitouch**：openstf/minitouch 仓库仅 jni 源码、无预编译 release（Releases 为空、libs/ 不存在）；MaaTouch 是活跃兼容实现，release v1.1.0 提供跨 ABI 的 dex（13.7KB APK），经 https://gh-proxy.com/ 镜像下载（GitHub 直连与 ghfast 超时）。
- **通信走 app_process stdin/stdout，不做 socket/forward**：读源码确认主类 com.shxyke.MaaTouch.App 从 STDIN 读、握手写 STDOUT（`^ 10 720 1280 255` / `$ 255`，无 v 行），未内置 socket server；stdin 模式配合独立读线程/存活检测/看门狗，可靠性等价且不占端口。
- **US2（原 US3）仅改默认值**：执行器每次轮询经 capture() 取新帧，stream 毫秒级、on-demand 截图耗时自然限流，不会高频截图；显式指定间隔的节点不受影响。
- 否决：F3 模板匹配改灰度（用户需色彩判断领取状态、且非大头）；原 US2（ROI/位置缓存）经核实为伪命题已删除（素材均用贴合小 region）。

## 给下一个 agent 的注意事项

- 触控在**设备装饰器层**（SynchronizedDevice(FastTouchDevice(AdbDevice, backend))），daemon/workbench 复用 main 传入的同一 device，**勿重复装配/重启**。
- MaaTouch 是 dex/APK：放 assets/runtime/maatouch/maatouch，**无 ABI 子目录、无需 chmod、无 adb forward**。
- 真实 config（不入库）当前 stream+maatouch；回滚设 touch_source: adb。
- 工作区有大量用户在制品（assets/interrupts、assets/tasks、web、_diag/_scan、artifacts/ 等），**严禁 add/改/提交**；提交严格只 add 本次文件。
- 遗留待核对：broadcast-popup 是否误检（16×17 单锚点特征过少）；inventory-space-not-enough-smelt-low-equ 与 smelt-low-equip 是替代还是并存未知。
