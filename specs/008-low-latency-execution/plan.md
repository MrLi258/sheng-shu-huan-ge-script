# 实施计划：低延迟执行（spec 008）

**Feature**: `specs/008-low-latency-execution/`
**Spec**: `spec.md`

## 技术上下文

**语言/框架**：Python 3.12（uv），React 19 + Vite + TypeScript（前端）。
**主要依赖**：opencv-python、numpy、fastapi、uvicorn、pytest；RapidOCR（可选）。
**存储**：本地 YAML/JSON 配置与素材，无数据库。
**测试**：pytest（后端）、vitest（前端）、playwright（e2e）。

**关键技术决策**：

1. **常驻触控通道**：采用 MaaTouch（minitouch 输入协议的安卓原生兼容实现）。它以 dex/APK 形式经 `app_process` 在设备端常驻运行，主机通过该持久进程的 **stdin 下发指令 / stdout 读取握手**；无需 `adb forward`、不占本地端口。
2. **设备装饰器**：新增 `FastTouchDevice`（装饰 `AdbDevice`），tap/swipe 优先走触控后端，写入前不可用回退 adb，写入中途结果不确定则上抛。
3. **更快条件响应**：wait-until 默认轮询间隔 0.5s → 0.2s；执行器每次轮询取"下一帧"评估，帧源差异由 capture 语义自然处理。

## Constitution Check

| 原则 | 评估 | 处理 |
|------|------|------|
| 真实优先 | 触控后端为独立可降级通道，默认 `adb`；启用 `maatouch` 后任何部署/握手/断线失败都自动回退 adb input，不改变任务结果 | 启动失败降级、运行中断线回退，真机验证 handshake/actions/fallback/uncertain |
| 视觉可复核 | 触控后端健康/统计与事件经现有事件通道暴露；动作仍在 action_gate 之后执行 | 复用 event_sink，前端可观察健康状态 |
| 显式授权 | 触控仅改变"如何注入"，不改变执行授权三级与禁点区；dry-run 不下发 | 注入路径在现有授权与门禁之后 |
| 分层解耦 | touch.py 独立模块，FastTouchDevice 为设备层装饰器，对工作流/调度透明 | 不侵入 executor 动作语义，仅替换注入通道 |
| 渐进可验证 | touch_source 默认 adb（现状不变），显式切换才启用；US2 仅改默认轮询 | 配置开关 + 分阶段验证脚本 |

## 项目结构

```
src/shengshu_bot/
├── touch.py                  # MaaTouchBackend：Popen 持久 app_process、stdin 下发、stdout 握手、看门狗重连；纯函数（握手解析/坐标映射/指令构建）
├── device.py                 # FastTouchDevice 装饰器（三分支：后端注入/写入前回退/不确定上抛）
├── config.py                 # DeviceConfig: touch_source（默认 adb）、touch_assets
├── cli.py                    # 装配 FastTouchDevice + 触控后端生命周期（start/容错降级/close）
└── workflow/descriptors.py   # wait-until poll_interval_seconds 默认 0.2
assets/runtime/maatouch/
└── maatouch                  # MaaTouch APK（dex，跨 ABI，随包入库；无 ABI 子目录）
scripts/verify_touch.py       # 分阶段验证：handshake/actions/fallback/uncertain
```

## 决策

### 1. 触控实现：MaaTouch + app_process stdin（而非原生 minitouch + socket forward）

**Decision**：使用 MaaTouch，release 产物为单个跨 ABI 的 dex/APK，经
`CLASSPATH=/data/local/tmp/maatouch app_process / com.shxyke.MaaTouch.App` 启动；
主机用持久子进程 stdin 写指令、stdout 读握手。

**Rationale**：
- openstf/minitouch 仓库仅含 jni 源码、**无预编译 release**（GitHub Releases 为空，libs/ 不存在），自行 NDK 编译成本高且不可复现。
- MaaTouch 是 MaaAssistantArknights 维护的活跃兼容实现，release v1.1.0 提供跨 ABI 的 dex（不依赖 CPU 架构），协议与 minitouch 兼容并扩展按键/文本。
- app_process 程序天然以 stdin/stdout 通信，无需 localabstract socket 与 `adb forward`，不占本地端口、无端口冲突；主机侧一次 tap 仅写入管道，实测 **0.03ms**（对比 adb input ~90ms 地板）。
- stdin 缓冲/断管风险由实现严格管理：写入前检测进程存活（不可用→可回退），write/flush 中途失败→结果不确定、禁止重试；看门狗线程检测进程退出并自动重连。

**Alternatives considered**：
- 自行 NDK 编译 openstf/minitouch：构建链重、跨 ABI 维护成本高。
- 设备端再套 localabstract socket + adb forward：MaaTouch 未内置 socket server，额外封装复杂、引入端口占用。
- 持久 adb shell stdin（早期 research 曾列为不采用）：经评估，配合独立读线程、进程存活检测与看门狗，可靠性与 socket 方案等价，且更简单——故采纳。

### 2. FastTouchDevice 失败三分支真值表

| 后端结果 | 装饰器行为 | 最终注入次数 |
|---------|-----------|-------------|
| 写入成功 | 不调用 inner | 1（后端） |
| 写入前不可用（TouchUnavailable） | 回退 inner.tap | 1（adb） |
| 写入中途失败（TouchInjectionError） | 直接上抛，不回退不重试 | 0 或 1（未知），靠上层处置 |

### 3. wait-until 默认 0.2s 的安全性

- stream 帧源：capture() 等待下一帧（毫秒级），轮询节奏 ≈ max(帧间隔, 0.2)，目标出现最多约 0.2s 后响应。
- on-demand 帧源：capture() 为 screencap（~660ms），循环被截图耗时自然拉长，不会产生高频截图轰炸；节奏不劣于现状。
- 已在 yaml 显式指定 poll_interval_seconds 的节点不受默认值影响（渐进、不破坏现有配方）。

## 验证与风险

**验证步骤**：
1. `scripts/verify_touch.py handshake`：部署+握手，输出 max_contacts/max_x/max_y/max_pressure。
2. `scripts/verify_touch.py actions --yes`：安全点测 tap/swipe 主机侧延迟，截图复核无副作用。
3. `scripts/verify_touch.py fallback / uncertain`：验证回退恰好一次、不确定不重复。
4. 全量 `pytest` 全绿；启用 `touch_source: maatouch` 后挂机 30 分钟，核对无重复点击/漏点。

**风险与缓解**：
- app_process 在部分设备被限制 → 握手失败即降级 adb，不阻断。
- 触控进程被杀 → 看门狗重连，期间动作回退 adb。
- 高频轮询增加 CPU → 0.2s 间隔 + 小 region 匹配（1–2ms），开销可忽略。

**回滚策略**：配置 `touch_source: adb` 即完全回到现状；代码路径独立、无数据迁移。
