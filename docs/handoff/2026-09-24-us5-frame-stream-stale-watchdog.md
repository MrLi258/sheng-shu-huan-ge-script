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

---

## 2026-09-24 下午追加：前端体验修复（已提交）+ 两个暂缓/待修问题

### A. 前端「创建文档」体验修复（已提交 `07fafab`）

- 问题：ID 框误带首尾空格 / 全角连字符时，只得到笼统的「弹窗 ID 无效」，难以自查。
- 修复（`web/src/DocumentControls.tsx`）：提交前对 `id/name` 做 `trim()` 并回显；前端前置正则校验，不合法时提示「ID 只能含小写字母、数字和半角连字符"-"，以字母或数字开头，首尾不能有空格」；移除 input 上原生 `pattern`（它在 trim 前用带空格原始值拦截提交，导致 trim 逻辑不触发）。新增 2 个组件测试，vitest 93 全过、`pnpm build` 通过并随提交 static 产物。

### B.【已修复 2026-09-24】多点比色探针选点稳健性（smelt 漏检根治）

- 已确认的根因（smelt-low-equip 漏检）：`vision.py build_pixel_probe` 选点 = 四角内缩 + 中心 + 「与中心灰度差最大点」；最后这个「差异最大点」极易选到孤立偶发杂色（smelt 旧 gate 模板里红色 BGR(25,0,211)，dx325/dy8）。游戏改文案后该杂色消失，探针在 matchTemplate 之前误杀（`orchestration/interrupts.py` all 模式探针 False 直接 `return None`，约 397–401），弹窗漏检、下游节点失败。前端调试不带探针、直接 matchTemplate，故仍显示 0.93。
- **已按治本方案修复（2026-09-24，两层防护）**：
  1. **取样稳健**（`build_pixel_probe`）：候选 = 四角内缩 + 中心 + 稀疏网格；只保留 3×3 邻域内同簇（每通道差 ≤25）≥3 的稳定结构色，剔除孤立 1–2 像素杂色；「差异最大特征点」改为只在成簇点内取（不再全图 argmax）。无成簇结构（随机噪声/纯细碎文字）时回退「四角+中心+全图差异点」，保证探针不退化、不轻易 disabled。
  2. **判定保守**（`passes`）：由「每个代表色都必须在（all）」改为「命中比例 ≥ 0.6 即放行」，个别/小簇代表色随文案变化消失不否决；背景整体不在场（命中 <0.6）仍拒绝，粗筛保持有效。
  3. 实测 smelt 旧 gate 探针 = 5 个弹窗浅灰白背景点 + 1 个旧文案红色文字点（红色实为 287 像素成簇、随文案整体消失，非单像素杂色）；新画面（12:38/12:45 失败截图）红色缺失但背景在，5/6=0.83 ≥0.6 → **passes=True**（修复前 False）。
  4. 新增 3 单测（孤立杂色剔除、特征色块变化放行、背景不在场仍拒绝）；全量后端 **540 passed**（129.43s）。
- 备注：用户已新建 `inventory-space-not-enough-smelt-low-equ` 弹窗，可能替代 smelt-low-equip，与本修复独立。

### C.【已修复 2026-09-24】`cv2.imdecode !buf.empty()` 空缓冲穿透

- 现象：`daily-activity-exp` 节点 `wait-exp-dungeon-over`（wait-until `matches("home")`，timeout 600）报 `OpenCV ... loadsave.cpp:1291 error (-215) !buf.empty() in cv::imdecode_`；报错前刚处理完 broadcast-popup（该弹窗在多场景反复出现，高度疑似误检，待下次核对画面）。
- 根因：`device.py AdbDevice.screenshot`（113–127）中 screencap exec-out 偶发返回**空 raw**（设备卡顿/画面切换，退出码 0 但 stdout 空），`cv2.imdecode(np.frombuffer(b''))` 直接抛 `cv2.error: !buf.empty()`；而 `except` 只捕获 `DeviceError`，**cv2.error 穿透 3 次重试逻辑**直接冒泡到 matches → 任务失败。已排除模板问题：`states/home.png` 正常（3818B，解码 28×86×3）。
- **已按推荐方案修复（2026-09-24）**：
  1. `device.py`：imdecode 前判空 raw（置 DeviceError「空数据」走重试）；`except` 增加 `cv2.error` 并包装为 DeviceError，进入重试而非穿透；
  2. `frame.py`：帧解码加 `len(jpeg)<=4` 空帧检查 + `try/except cv2.error`，均计入 bad_frames；
  3. 新增 3 单测（device 空 raw 抛 DeviceError、device cv2.error 重试恢复、stream 空/坏帧计数且正常帧仍接收）；
  4. 全量后端 **537 passed**（113.98s）。

---

## 2026-09-24 收尾：spec007 US6 代码收尾 + 三份 HTML 指南复制适配（已提交，MR !1 更新）

### D. spec007 US6 纯代码收尾
- **T037/T038 周期聚合事件**：`popup_monitor.py` `__init__` 加 `event_sink/stats_interval/clock`（stats 计时用可注入 clock，节拍 deadline 保持真实 monotonic）；`_run` 周期（`MONITOR_STATS_INTERVAL=30s`）发 `popup-monitor-stats`，载荷 `detection=recognizer.stats`、`frame_source=frame_source.stats()` 或 None；删除 arbiter submit 死分支、清理 import。新增 `tests/test_popup_metrics.py`（2 测试：到点持续发、未到点不发）。
- **T040 删死代码**：`popup_handler.py` 旧 `PopupHandler` 类及仅它使用的 import（TaskContext/TaskResult/TaskDefinitionLoader/PopupDefinition/PopupRecognizer/Path）；`popup_monitor.py` arbiter submit 死分支。
- **T043 文档**：新建 `docs/popup-detection.md`（弹窗机制手册 9 节）；`AGENTS.md` 架构地图加 `frame.py`、popup_monitor/handler 描述补门禁/周期 stats、specs 范围 001–006→001–007、文档索引加 popup-detection.md。
- **装配接线**：daemon.py / runs.py 共 5 处 PopupMonitor 全部接 `event_sink`，并用 `getattr(context,'event_sink',None)` 兼容简化 context。

### E. 三份 HTML 用户指南复制到 spec07 并适配
- 从 spec06 复制 workbench-user-guide / workflow-constraints-guide / yaml-configuration-guide。
- 策略：通用正文与 spec06 多账号/生命周期专题**全部保留**（仍有效功能），通过**新增 Spec07 专题段**承载帧源/门禁/探针/帧差/熔断/超时/指标；顺带修复原文件游离在 `</main>`/`</html>` 外章节无挂载脚本的问题（统一 DOMContentLoaded append 回 main）。
  - workflow-constraints-guide：新增 `popup-realtime-constraints`（7 类机制约束表），与保留的 multi-account/lifecycle 段合并挂载。
  - workbench-user-guide：新增 `popup-realtime-workbench`（帧源选择 / 门禁观察 / 静止省流 / 熔断指标）。
  - yaml-configuration-guide：新增 `popup-realtime-yaml`（`device.frame_source` 配置 + 弹窗行为事件核对），说明门禁/探针/熔断/超时**不新增 yaml 字段**。

### F.【已修复】action_gate 30ms 墙钟预算导致的随机 fail-open 漏拦（测试 flaky）
- 现象：全量 pytest 中 `test_sc001_no_task_tap_while_popup_alive` 随机若干 case 失败，失败 case 随运行/负载变化（单跑 [13]、全量 [42/56/99]）；弹窗已注入却仍点到任务目标。
- 根因：`action_gate` 用墙钟判定 fast 检测是否超 `ACTION_GATE_FAST_BUDGET_SECONDS=30ms`，超预算即 **fail-open 放行**（US1 时效契约）。进程被调度抖动/GC/CPU 抢占挂起几十 ms 时，即使 detect 本身很快也会踩中 → 弹窗在场却 allowed=True，monitor 未启动/未扫描的窗口期漏拦。
- 修复（测试侧，逻辑与性能解耦）：加 autouse fixture 把预算放宽到 10s（同步 patch popup_handler 模块与测试模块 from-import 副本），100 case 确定性验证门禁逻辑；fail-open 契约专用测试（slow_clock 按 2×预算构造）仍照常通过。生产 30ms 常量与时效契约不变。
- **【治本建议，暂不处理】**：fail-open 前加一道廉价安全网——超预算时先用像素探针 / 上一帧"已知在场且未确认关闭"状态复核，确认在场则拦截，仅在无法确定时放行，消除"进程短暂挂起即漏拦"窗口；触及 US1 契约，需补测试与真机。

### 验证
- 后端 pytest：**542 passed**（136.37s），连跑两次稳定、flaky 消除，全绿。
- 前端：本次未改前端源码，无需 build。

### 仍未完成（如实标注）
- T022/T042 真机 benchmark（--contention/--detect）回填、quickstart §4 五项逐项验收；T027 为三类纯 OCR 弹窗采非文字 gate 图——均依赖真机/机会性。
- broadcast-popup 是否误检未最终证实（16×17 单锚点特征过少）。
- 阶段三 minitouch 不在范围。
