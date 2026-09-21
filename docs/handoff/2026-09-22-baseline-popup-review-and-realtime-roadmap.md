# 交接：基线整理 + 弹窗机制评审 + 实时检测调研路线

- 日期：2026-09-22
- 操作者：doubao
- 分支：main（基线整理直接提交于 main；此后功能开发走短分支 + MR）

## 本次目标

1. 建立 Codex / Doubao 双 AI 协作的工程基础设施（AGENTS.md、handoff、git 基线、Gitee 私有仓流程）。
2. 评审弹窗去除机制设计，定位真实使用中"弹窗多了之后检测不及时、主线在弹窗遮挡下继续盲点导致失败"的根因。
3. 调研业界（按键精灵/大漠/Auto.js/Poco/Airtest/SikuliX/scrcpy/学术界）实时弹窗检测方案，给出改造路线。
本会话**未改动任何业务代码**，仅做基线整理与评审调研。

## 已完成

### 1. git 基线整理（4 个提交）

- `64e9c5a` chore: 素材纳入版本控制，忽略回收站/运行期状态/临时构建目录
  - `.gitignore` 放开全部素材忽略规则；新增忽略 `assets/.trash/`、`config/account-completion-state.json*`、`dist-rebuild/`、`build-static/`、`web/dist-*/`。
  - 删除误放的 0 字节文件 `src/AccountLifecyclePanel.tsx`（正式文件在 `web/src/AccountLifecyclePanel.tsx`）。
- `9c896fb` feat(assets): 全量纳入任务/场景/弹窗素材（787 文件；含移除已废弃的 click-outside-close 弹窗）。
- `c116aca` feat(spec-006): 多账号串行编排与生命周期图（110 文件，含此前工作区全部未提交代码、spec 006、测试、example 配置、宪章更新）。
- `30590b1` chore(workbench): 重建离线前端产物（旧 index-Dtl9qPVg.js/index-GA2rQJMQ.css → index-DW5cJwlD.js/index-joHXvJ7v.css）。
- 另提交 spec 005 用户指南更新（4 文件）与本协作设施（AGENTS.md、docs/handoff）。

整理前工作区有 205 个未提交改动；整理后 `git status` 干净（仅被忽略的临时构建目录与运行期状态）。

### 2. 弹窗去除机制评审结论

现状机制（是全项目设计最成熟的子系统）：`PopupMonitor` 守护线程只截图检测不动作 → `observe()` 做 stable_hits 去抖/cooldown/入队 → `RuntimeArbiter` 优先级队列（popup 优先于 scheduled）→ 工作线程仅在 `_checkpoint()`（节点边界、`_sleep` 内每 100ms、confirm 复核）drain 弹窗；处理前强制 fresh-screenshot 复核；嵌套链有 stack/max_depth/chain_timeout/stack_batches 防护。

优点：线程隔离、动作前复核、嵌套死循环结构性封死、弹窗即 v2 工作流文档、安全分级一致。

发现的问题（行号为评审时快照，接手时以实际为准）：

1. **【真实痛点】检测延迟随弹窗数单调恶化**：monitor 每周期 = ADB screencap（0.2–0.4s，与工作线程抢 `SynchronizedDevice` RLock）+ detect（6 个 OCR 锚点弹窗每帧各跑一次 RapidOCR，约 0.6–1.8s 为最大头；模板约 0.1–0.2s）+ 固定 wait 0.5s ≈ 1.3–2.5s；`stable_hits=2` 翻倍到 2.6–5s 才入队。消费侧 tap/swipe/input 前只查 preemption 令牌、不 drain 弹窗队列，存在盲点窗口；且工作线程动作越密集 monitor 抢锁越少（最坏相关性）。
2. OCR 锚点检测异常会抛 VisionError 杀死 monitor 线程，导致全局 automation_blocked（`orchestration/interrupts.py` detect 内），与模板锚点的容错不对称。
3. detect 中用 `eval()` 求 OCR 锚点 condition（有 accepted/matched/and/or/not 白名单，风险可控但建议改为安全求值器）。
4. 27 个弹窗 priority 全为 1000，优先级机制闲置。
5. **疑似 bug 待肉眼核对**：`assets/interrupts/if-smelt-dragon-furnace/workflows.yaml` 的 close-popup 分支（选"不熔炼"）click-close-btn 的 target 写成 `template: ensure`（确认按钮，region 408,681），疑似应为已定义的 `close-btn`（606,384）。
6. `vision.py` 的 match 每次 `cv2.imread` 不缓存模板。
7. 死代码/小瑕疵：`popup_handler.py` 旧 `PopupHandler` 类零引用；`interrupts.py` 重复 import re；monitor 中 `if self.arbiter and not self.observe` 死分支。

### 3. 业界调研与三级改造路线（用户目标：弹窗一出现就能检测到）

业界五个通用机制：
1. 常驻帧流取代按需截图：大漠 BindWindow dx hook DirectX/OpenGL；minicap 原生读 framebuffer + socket 推流（10–30ms/帧，10–40fps，缓冲满丢帧）；scrcpy 硬件编码流（30–120fps、延迟 35–70ms、控制 5–10ms，比 snapshot 快 10–20 倍）；按键手机版底层为纹理拉流+缓存。
2. 一帧多检/共享帧：按键 KeepCapture/ReleaseCapture。
3. 检测原语分级（成本差万倍）：多点比色（微秒，FindMultiColor；找图算法是"先找模板左上角色点再逐像素验证"）→ 小区域模板（毫秒）→ 点阵字库（大漠 FindStrFast）→ 通用 OCR（百毫秒）→ YOLO 一次前向检出全部弹窗（成本与弹窗数无关；PopSweeper，arXiv:2412.02933，专门解决移动 GUI 阻断弹窗）。
4. 帧差/像素变化门控：SikuliX Region.onAppear/onChange/observe。
5. 后台监测 + 动作前门禁两条腿：按键串行范式在每个动作间穿插廉价检测；Auto.js 无障碍事件推送对游戏 SurfaceView 自渲染无效；Poco watcher 需游戏接入 SDK（第三方网游不适用）。

三级路线：
- **第一级（不换帧源，延迟压到 0.5s 内）**：共享帧 context（revision/时间戳，monitor 不再自取帧）；锚点角点多点比色门控 + 分区降采样帧差（静止全跳过）；模板 imread 启动缓存；6 个 OCR 锚点降级为粗筛命中后二级确认；tap/swipe/input 前加弹窗队列门禁；高置信锚点 stable_hits=1。
- **第二级（达到真正实时 30–100ms，用户目标的关键）**：接入 minicap（雷电 x86 兼容性好，可参考 Airtest 封装）或 scrcpy（py-scrcpy-client）常驻帧流，后台线程持续刷新最新帧、缓冲满丢帧，ADB screencap 退化为兜底；触控可选 minitouch。曾提议先实测雷电上 screencap 与 minicap/scrcpy 帧率对比，**尚未执行**。
- **第三级（弹窗 50+ 时）**：轻量 YOLO 检测器一次推理检出全部弹窗，模板退化为点击前精定位；或做通用弹窗结构检测器（遮罩+底板+X）；原生弹窗（充值/权限/公告 webview）补 uiautomator/无障碍事件通道。

## 验证状态

- 后端 pytest：基线整理**前**实测 330 项全绿；整理后应再跑一次确认（提交未改代码，预期不变）。
- 前端：`workbench/static` 新产物为工作区既有构建（index-DW5cJwlD.js），本次未重新构建；本机 pnpm 不在 PATH（node 可用、web/node_modules 存在，可用 corepack 启用 pnpm）。接手改前端后需重新 build 验证。
- 真机：本会话未连接设备，未做真机验证；弹窗延迟数字为代码分析估算，第二级开工前应先做帧率实测。

## 远程仓库（已就绪）

- Gitee 私有仓：https://gitee.com/lijintao1730890932/sheng-shu-huan-ge-script.git ，main 已首次推送并跟踪 origin/main（2026-09-22）。
- 网络备忘：本机全局 git 代理为 Clash 7897（协议头必须是 http://）；已在 ~/.gitconfig 为 gitee.com 单独配置直连（`[http "https://gitee.com/"] proxy =`）。Gitee 推送认证用用户名 + 私人令牌（非登录密码）。

## 未完成与下一步（按优先级）

1. 为弹窗实时检测改造开 spec 007（走 Spec Kit 流程），从第一级地基做起；动代码前先实测三种截图通道在雷电上的帧率/延迟。
3. 核对疑似 bug：if-smelt-dragon-furnace close-popup 分支 target。
4. 遗留：daily-signin 是唯一 schema_version:1 任务，被加载器拒绝，但仍被 config/automation.yaml 与 account-plans.yaml 引用（迁 v2 或移除引用）；空目录 assets/tasks/dynamic-challenge、system-home。
5. 临时构建目录（web/dist-*、dist-rebuild、build-static，各 3 文件）已忽略但未删除，用户可自行清理。

## 决策记录

- **素材方案 A**：素材（assets 下 png/yaml/json）纳入 Gitee 私有仓版本控制；config 凭据类（config.yaml、automation.yaml、accounts.yaml、account-plans.yaml、account-lifecycle.yaml、account-completion-state.json）继续 ignore。理由：素材是功能不可分割的一部分，MR 必须能复现运行；私有仓规避游戏截图版权问题。
- **分支策略**：main 受保护不直推；按目标开短分支（feat/xxx）提 MR、合并即删；不按人开长分支；同目标可赛马开双分支；同机并行用 git worktree（真机/ADB/端口仍串行）。用户本人任集成者。
- 不走无障碍事件路线：游戏 SurfaceView/Unity 自渲染 UI 不在控件树中（仅原生弹窗可用，留作第三级补充通道）。

## 给下一个 agent 的注意事项

- 开工先读 AGENTS.md + 本文件 + 相关 spec/tasks.md；收工必须写新 handoff。
- 弹窗改造动代码前，关键文件重新通读（行号可能已漂移）：`orchestration/interrupts.py`、`popup_monitor.py`、`popup_handler.py`、`arbiter.py`、`workbench/daemon.py`、`workflow/executor.py`（_checkpoint/tap/swipe/input）、`device.py`（SynchronizedDevice 锁）、`vision.py`（imread）。
- 6 个 OCR 锚点弹窗：auction-notice、elf-equipment-full-notice、equipment-inventory-full-notice、inventory-full-notice、knowledge-answer、star-core-full-notice。
- 改 web/ 源码后必须 `pnpm build` 并把 `src/shengshu_bot/workbench/static/` 产物一并提交。
- 真实 config 与账号数据严禁提交、严禁在未授权时操作真机。
