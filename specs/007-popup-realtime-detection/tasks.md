---
description: "Task list for spec 007 popup realtime detection (阶段一)"
---

# Tasks: 弹窗近实时检测与动作前门禁（阶段一）

**Input**: Design documents from `/specs/007-popup-realtime-detection/`（plan.md / spec.md / research.md / data-model.md / contracts/pipeline-and-gate.md / quickstart.md）

**Tests**: 本特性 spec SC-005 与宪章 IV 要求测试为合并门槛，所有任务含测试；遵循"先写失败测试再实现"。命令：`uv run pytest -p no:cacheprovider`。

**Organization**: 任务按用户故事分组；Foundational 完成前不得开始用户故事。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 可并行（不同文件、不依赖未完成任务）
- **[Story]**: US1~US6 对应 spec.md 六个用户故事
- 每个任务含确切文件路径

---

## Phase 1: Setup（共享准备）

**Purpose**: 建立测量基线与目录骨架

- [ ] T001 创建 `scripts/benchmark_capture.py` 骨架：`--channel screencap --frames N --contention` 参数，经 `AdbDevice`/`SynchronizedDevice` 连续截图并打印单次耗时 p50/p95/max 与估算帧率（真机执行，结果记录到本文件末尾与 handoff）
- [ ] T002 [P] 在 `specs/007-popup-realtime-detection/` 下新建 `benchmark-baseline.md`，按 quickstart §3 表格预留现状基线/改造后对比记录位（数值待真机填，未测不得填数）

---

## Phase 2: Foundational（阻塞性地基）

**Purpose**: FrameSource 帧源抽象、共享帧接线、模板缓存——所有 US 的前置。

**⚠️ CRITICAL**: 本阶段完成前不得开始任何用户故事。

- [x] T003 [P] 写 `tests/test_frame_source.py`：latest 帧龄内复用同 revision、超龄 capture、首帧不返回 None、截图失败 revision 不自增、stats 计数守恒（captures+reuses=调用数）、clock 注入可控
- [x] T004 实现 `src/shengshu_bot/frame.py`：`FrameSnapshot`、`FrameSource` 协议、`FrameSourceStats`、`OnDemandFrameSource`（RLock + latest(max_age)/capture()/stats()，契约见 contracts C1）
- [x] T005 [P] 写 `tests/test_template_cache.py`：二次匹配不再 imread（monkeypatch cv2.imread 断言调用次数）、覆写模板后 mtime 变化自动重读、`invalidate_template_cache(None)` 全清、`invalidate_template_cache(path)` 单清
- [x] T006 实现 `src/shengshu_bot/vision.py` 模板缓存：`dict[abs path -> (mtime, ndarray)]`，改造 `match/find_all/best_confidence` 读缓存，新增 `invalidate_template_cache()`；缓存数组只读语义在 docstring 声明
- [x] T007 接线帧源到运行时：`src/shengshu_bot/runtime.py` 的 `TaskContext` 增加 `frame_source: FrameSource | None` 字段（注：context.frame 名称已被 popup_stage dict 占用，故命名 frame_source），`screenshot()` 改为 `frame_source.capture()`（保持 screen_revision/last_screen/event_sink 语义不变）；`daemon.py`/`runs.py` 三处生产装配点注入同一 OnDemandFrameSource 到 context 与 monitor，daemon 热更弹窗后清模板缓存
- [x] T008 改造 `src/shengshu_bot/orchestration/popup_monitor.py`：经 FrameSource 取帧（本轮先 `latest(max_age=min poll_interval)`，替换直接 device.screenshot），recognizer.detect 传入 frame_revision（模板锚点 MatchResult 透传，OCR 分支留待 US3）；保持"只检测不动作"铁律
- [x] T009 跑全量 `uv run pytest -p no:cacheprovider`，修复接线导致的既有测试（test_nested_popups 内 stub vision.match 补 screen_revision 关键字），330 基线 + 新增 16 测试全绿（346 passed），地基分两个提交落地（e29a16a、b9ea6b8）

**Checkpoint**: 工作线程与监测线程共享同一帧源、模板不再每帧解码，既有行为不变、测试全绿。

---

## Phase 3: User Story 1 - 弹窗遮挡下绝不发出错误动作 (Priority: P1) 🎯 MVP

**Goal**: tap/input/swipe 发出设备调用前，弹窗队列已 drain 且当前帧快速检测无弹窗；100 次注入 0 错误动作（SC-001）。

**Independent Test**: FakeDevice 合成帧序列，动作节点前随机插入弹窗帧，断言 device.actions 无弹窗帧上的任务点击，且弹窗工作流被执行、任务重新定位后成功。

- [x] T010 [P] [US1] 写 `tests/test_popup_action_gate.py`：(a) pending 弹窗在 gate 中被 drain；(b) 当前帧新弹窗经 fast 检测命中→allowed=False、instant_detected 含该 ID、处理后节点重试成功；(c) fast 模式 ocr_runs 恒为 0；(d) fast 超 30ms 预算（注入慢 clock）budget_exceeded=True 且动作放行；(e) DRY_RUN 只扫描不处理不动作；(f) CONFIRM 模式门禁发生在用户确认之后；(g) 禁点异常优先于门禁
- [x] T011 [P] [US1] 写 SC-001 参数化试验（同文件）：100 组随机（插入位置/弹窗 ID/停留帧数），断言弹窗帧存活期间无任务 tap/swipe、关闭动作执行、任务最终成功
- [x] T012 [US1] 在 `src/shengshu_bot/orchestration/interrupts.py` 为 PopupDefinition 派生 `uses_ocr` 标记（加载期，任一锚点为 OCR 元组即为 True），PopupRecognizer.detect 增加 `mode: "full"|"fast"` 参数，fast 模式跳过 uses_ocr 弹窗且断言不触达 ocr_service（契约 C2）
- [x] T013 [US1] 在 `src/shengshu_bot/orchestration/popup_handler.py` 实现 `ActionGateResult` 与 `NestedPopupHandler.action_gate(executor, *, node_id, action_kind)`：_guard → _drain(scan=False) → frame.capture() 快检（独立一次性 FrameDiffer 或无状态 diff）→ observe 入队并立即 drain → 汇总结果；fast 通道命中豁免 stable_hits 当轮处理（记入 instant_detected）；30ms 预算/50ms 硬上限
- [x] T014 [US1] 改造 `src/shengshu_bot/workflow/executor.py`：tap（约 :436）、input_text（约 :454）、swipe（约 :469 及 :471-477 追加动作）发出设备调用前统一调 `interrupt_checkpoint` 同源的 action_gate（经 context 注入，保持 None 时回退旧行为以兼容测试装配）；allowed=False 时放弃已定位坐标并重定位/重试，禁止补发旧坐标；保持禁点检查顺序与三级授权语义
- [x] T015 [US1] daemon.py 装配 action_gate 到 context（与 interrupt_checkpoint 同源于 nested），补/改工作台守护相关测试；全量 pytest 全绿后提交（feat: action gate）

**Checkpoint**: US1 可独立验收——任何弹窗遮挡下错误动作数为 0。

---

## Phase 4: User Story 2 - 弹窗出现后近实时被发现 (Priority: P1)

**Goal**: 现有截图通道下弹窗出现→入队 P95 ≤ 500ms（SC-002 L1 口径）；27→50 弹窗单帧耗时 +≤20%（SC-004）；监测不被动作密集饿死；长等待可独立发现。

**Independent Test**: 合成帧序列（干净帧→弹窗帧），注入模拟工作线程持锁，断言 monitor 在 max_age 内复用/取帧并检出；探针门控下 27 弹窗单帧耗时预算测试通过。

- [x] T016 [P] [US2] 写 `tests/test_pixel_gate.py`：模板贴入探针 True、纯色底/错图 False、K 点抽取确定性、<3×3 模板退化为 True、27 弹窗全部锚点探针构建成功且全量探针耗时 <5ms
- [x] T017 [US2] 在 `src/shengshu_bot/vision.py` 实现 `PixelProbe`（四角内缩+中心+最大对比点，默认 tolerance=18，向量化 passes(screen, pixel_region)）与从 TemplateSpec/模板数组构建探针的工厂
- [x] T018 [US2] 在 `src/shengshu_bot/orchestration/interrupts.py`：PopupDefinition 增加 `template_probes`/`anchor_regions`（加载期预构建，可选派生字段，不改 yaml schema）；detect 模板锚点先探针后 matchTemplate，探针拒绝计数；all 模式探针拒绝即短路
- [x] T019 [P] [US2] 写 `tests/test_monitor_shared_frame.py`：工作线程 capture 后 monitor latest 零设备调用拿到同 revision；工作线程长睡眠（不 capture）时 monitor 超龄自取发现弹窗；模拟动作密集持锁下监测周期 P95 断言
- [x] T020 [US2] 校准 monitor 周期：`popup_monitor._run` 用帧源后，interval 计时基于"本轮结束"且扣除检测耗时（固定节拍而非检测后再等满 interval）；输出周期/帧龄指标占位（US6 细化）
- [x] T021 [US2] 逐个核对 27 弹窗 interrupt.yaml 的 stable_hits：仅阈值 ≥0.95、小区域稳定锚点的弹窗显式改 1（参考现有 could-refound/stamina-draw/usable-items），其余保持 2；每个改动在提交信息列出依据，不确定的列入真机核对清单，不做自动降级机制
- [ ] T022 [US2] 扩 `scripts/benchmark_capture.py --contention`：检测侧耗时统计（单轮 detect 耗时、模板次数、OCR 次数、复用率），真机跑 27 弹窗动态/静止两组数据回填 benchmark-baseline.md；全量 pytest 全绿后提交（feat: pixel probes + shared-frame monitor）

**Checkpoint**: US2 可独立验收——P95 ≤500ms（真机数据）、探针门控生效、监测不再被饿死。

---

## Phase 5: User Story 3 - 静止画面近乎零成本 (Priority: P2)

**Goal**: 静止画面模板/OCR 调用为 0、检测 CPU 降 ≥90%（SC-003）；OCR 仅在粗筛命中后执行。

**Independent Test**: 连续相同帧 → is_idle 后 detect 返回 [] 且 template_matches=0、ocr_runs=0；局部弹窗帧仅相关 region 触发检测。

- [x] T023 [P] [US3] 写 `tests/test_frame_differ.py`：两静止帧 is_idle=True、首帧非静止、局部贴入弹窗后 region_changed 仅覆盖网格为 True、灰度噪声（±小值）不误触发、阈值边界用例（8 用例全绿）
- [x] T024 [US3] 在 `src/shengshu_bot/frame.py` 实现 `FrameDiffer`（12×20 降采样灰度网格、changed_cells/changed_ratio/is_idle、region_changed(NormalizedRegion)，阈值具名常量）
- [x] T025 [P] [US3] 写 `tests/test_recognizer_pipeline.py` 黄金用例：静止帧 template_matches=0/ocr_runs=0；OCR 弹窗前置模板不中时 ocr_service 零调用；all/any 聚合、priority 排序与改造前一致（用既有弹窗合成图回归）
- [x] T026 [US3] 重写 `PopupRecognizer.detect`（full 模式）为分级流水线：differ.update → 全局静止返回 [] → 逐弹窗分区帧差跳过 → 探针 → 模板（缓存）→ OCR（仅同弹窗模板锚点全过）；DetectionStats 计数（idle/region/probe/template/ocr）。另：锚点按"模板先、OCR 后"重排评估，与 yaml 书写顺序无关（工作台 UI 常把 OCR 排在前）
- [ ] T027 [US3] 数据层 OCR 二级化：核对 6 弹窗（auction-notice、elf-equipment-full-notice、equipment-inventory-full-notice、inventory-full-notice、knowledge-answer、star-core-full-notice）现有 anchors/states/actions 素材，可复用图在 interrupt.yaml 的 OCR 锚点前加模板锚点（all 模式）；无图者在 quickstart §5 清单标注"待真机采集"，不得伪造素材
  - 【进度 2026-09-22】用户已通过工作台为 auction-notice、elf-equipment-full-notice、star-core-full-notice 补 gate 模板（all），并新建第 7 个 OCR 弹窗 smelt-low-equip（自带 gate+OCR+处理动作）；4 者已由 test_recognizer_pipeline 参数化真实素材用例 + test_nested_popups star-core 用例覆盖。**仍待真机采非文字 gate 图：equipment-inventory-full-notice、inventory-full-notice、knowledge-answer**（当前为纯 OCR，活动帧仍各跑 1 次 OCR）。注意：现有 gate 图截的是标题条（含文字、与 OCR 区重叠），已实现"无弹窗零 OCR"，但若欲同族共用底板，后续应改截不含文字的底板/关闭钮/图标。
- [x] T028 [US3] 为每个改动的 OCR 弹窗补合成测试（模板不中→零 OCR；模板中+文字匹配→检出）；全量 pytest 全绿（485 passed，US2 基线 463 + US3 新增 22）；合成微基准：静止帧 detect≈4.55ms（OCR/模板增量 0）vs 活动帧≈1258ms，静止耗时降约 99.6%（真机数据待 T042）

**Checkpoint**: US3 可独立验收——静止零模板/OCR、6 弹窗 OCR 二级化（缺图项有采集清单）。

---

## Phase 6: User Story 4 - 识别异常不拖垮全局 (Priority: P2)

**Goal**: 单弹窗识别失败不影响其余弹窗（检出率 100%）、不杀监测线程，连续失败熔断、到期自恢复（SC-006）。

**Independent Test**: 注入 ocr_service 抛异常/坏模板路径，断言其余弹窗照常检出、detect 不外抛、健康状态迁移与事件正确、注入 clock 下 5 次失败熔断 30s、到期恢复。

- [x] T029 [P] [US4] 写 `tests/test_recognizer_isolation.py`：单弹窗 OCR 异常时其余弹窗 100% 检出；单弹窗模板异常不外抛；healthy→failing→circuit_open→（30s）→healthy 迁移（注入 clock）；popup-detect-error/popup-circuit-open/popup-recovered 事件载荷；熔断期 circuit_skipped 计数
- [x] T030 [US4] 在 `src/shengshu_bot/orchestration/interrupts.py` 实现 `PopupHealth`/注册表（data-model §7，阈值 5 次、冷却 30s 具名常量），detect 逐弹窗 try/except 接健康状态与事件，熔断期跳过；错误消息不得含凭据/图像数据
- [x] T031 [US4] 以白名单布尔求值器替换 `eval()`（仅 accepted/matched/and/or/not/括号），删除重复 `import re`；补条件表达式单测（合法式真值表、非法式在 load_interrupts 被拒）
- [x] T032 [US4] 改 `popup_monitor._run`：单轮异常不再 `return` 杀线程（区分设备级致命错误与识别级错误：设备连续失败按有限退避重试并上报，识别错误交给健康状态）；补 monitor 线程存活测试
- [x] T033 [US4] 全量 pytest 全绿后提交（fix: isolate per-popup recognition failures）

**Checkpoint**: US4 可独立验收——任意单弹窗故障下监测线程存活、其余弹窗检出率 100%、可自恢复。

---

## Phase 7: User Story 5 - 画面获取方式可替换 (Priority: P2)

**Goal**: 统一最新画面入口；阶段二帧流仅新增帧源实现，业务/检测/门禁零改动；流不可用降级截图（SC-007 接口侧就绪）。

**Independent Test**: FrameSource 协议契约测试——同一合成画面经两种帧源实现（OnDemand 与一个测试用 FakeStreamFrameSource）喂给 recognizer，检出集合 100% 一致；FakeStream 断流后 capture 自动降级。

- [x] T034 [P] [US5] 写 `tests/test_frame_source_contract.py`：用测试内 `FakeStreamFrameSource`（缓冲最新帧、可模拟断流）验证 latest/capture/stats 协议；同一画面两实现喂 PopupRecognizer 检出集合一致；断流时 capture 走 screencap 兜底
- [x] T035 [US5] `src/shengshu_bot/frame.py` 实现真实 `StreamFrameSource`（minicap 常驻帧流，提前实施阶段二：后台收帧/指数退避重连/帧龄看门狗）与 `build_frame_source` 单一构造点；daemon/runs 装配处按配置选择帧源（on-demand/stream），stream 自动注入 OnDemand 作降级兜底
- [x] T036 [US5] 核对所有取帧调用点（grep `device.screenshot()`/`.screenshot(`/`.capture(`/`.latest(`）：业务/工作线程统一 `context.screenshot → frame_source.capture`、监测经 `frame_source.latest`；白名单例外（非业务、允许直接 device.screenshot）：cli.py doctor 自检、server.py 工作台手动采集接口、scripts/ 测量脚本；frame.py docstring 说明；提交（refactor: frame source seam）

**Checkpoint**: US5 可独立验收——帧源接缝单一、契约测试证明可替换与降级。

---

## Phase 8: User Story 6 - 检测时延可观测 (Priority: P3)

**Goal**: 帧龄、检测耗时、门控跳过、门禁拦截有结构化指标与事件，可支撑 SC 验收统计。

**Independent Test**: 合成运行后 stats 快照数值与手动计数一致；事件经 fake event_sink 全量收到。

- [ ] T037 [P] [US6] 写 `tests/test_popup_metrics.py`：FrameSourceStats/DetectionStats/门禁计数在一组确定性帧序列后的数值断言；popup-monitor-stats 周期事件（注入 clock）、popup-action-gated 载荷断言
- [ ] T038 [US6] 实现 stats 聚合与事件接线（interrupts.py/popup_monitor.py/popup_handler.py，data-model §8/§10），周期 30s 发 popup-monitor-stats；action_gate 发 popup-action-gated
- [ ] T039 [US6] 完善 `scripts/benchmark_capture.py` 输出机器可读结果（JSON 落 logs/ 或打印），含 SC-001/002/003/004 所需字段；提交（feat: popup detection metrics）

**Checkpoint**: US6 可独立验收——指标可导出、验收数据可复算。

---

## Final Phase: Polish & Cross-Cutting

- [ ] T040 删除死代码：`popup_handler.py` 旧 `PopupHandler` 类（确认零引用后）、`popup_monitor.py` `if self.arbiter and not self.observe` 死分支；grep 确认无引用，补删后全量测试
- [ ] T041 全量门槛：`uv run pytest -p no:cacheprovider` 全绿；本期未改前端，确认无需 `pnpm build`（若有 static 改动则构建并提交产物）
- [ ] T042 真机验收（用户在场、execute 授权）：按 quickstart §4 五项场景逐项执行，结果如实写入 `docs/handoff/` 新交接；benchmark 数据回填 benchmark-baseline.md；未验证项明确标注
- [ ] T043 更新文档：`docs/` 弹窗手册补充帧源/门控/门禁/熔断机制说明；AGENTS.md 架构地图在架构变化时同步（frame.py、action_gate）；handoff 记录阶段二上马建议（基于真机 P95 数据）
- [ ] T044 MR 准入自查：pytest 全绿 + handoff 已更新 + 素材变更随 MR + 无 config/凭据/运行期产物入库（git diff 审查）；推送分支并在 Gitee 创建 MR 到 main

---

## Dependencies & Execution Order

### Phase Dependencies

- Phase 1 Setup：无依赖。
- Phase 2 Foundational：阻塞全部 US（T003→T004；T005→T006；T007 依赖 T004/T006；T008 依赖 T007；T009 收尾）。
- US1（Phase 3）：依赖 T004/T007/T008；T012 是 T013 的前置；T013→T014→T015。
- US2（Phase 4）：依赖 Foundational；T017→T018；T016 与 T019 可并行；T022 收尾需 T018/T020。
- US3（Phase 5）：T024→T026；T026 依赖探针（T017/T018，US2）；T027 数据层可与 T023-T026 并行准备。
- US4（Phase 6）：依赖 detect 流水线成型（T026）以免重复重构；T030→T032。
- US5（Phase 7）：依赖 T004 接缝；契约测试 T034 可在 T026 后任意点进行。
- US6（Phase 8）：依赖各 stats 产生点就位（T013/T026/T030）。
- Polish：全部期望 US 完成后。

### User Story Dependencies

- US1（P1，MVP）：仅依赖 Foundational，可最先交付。
- US2（P1）：依赖 Foundational；探针（T017/T018）被 US3 流水线复用。
- US3（P2）：复用 US2 探针；其余独立。
- US4（P2）：建议在 US3 流水线重写后做，避免两次改 detect 结构。
- US5（P2）：仅依赖 Foundational 接缝，与 US2~US4 代码面冲突小。
- US6（P3）：汇总性质，最后做。

### Parallel Opportunities

- T002 ∥ T001；T003 ∥ T005；T010 ∥ T011（同文件则串行，注意 tests/test_popup_action_gate.py 相同，实际 T010/T011 由一人顺序写）；T016 ∥ T019；T023 ∥ T025；T027（素材核对，不碰 .py）∥ T023-T026；T029 ∥ 文档准备；T037 ∥ T039 骨架。
- 单人执行按编号顺序；双 AI（worktree）分工建议：轨道 A 做 US1+US2（动作链与监测热路径），轨道 B 做 US4+US5（隔离/接缝），US3 流水线文件（interrupts.py）为汇合点，必须串行合并、禁止两边同时重写 detect。

---

## Implementation Strategy

### MVP First（US1）

1. Phase 1 + Phase 2（帧源/缓存地基，行为不变）。
2. Phase 3（US1 动作前门禁 + 100 次注入 0 误动作）。
3. 停机验证：即使监测延迟仍在，错误动作已被物理拦截——这是最小可交付价值。

### Incremental Delivery

1. 地基 → US1（安全兜底）→ US2（快检出，P95 达标）→ US3（静止零成本）→ US4（韧性）→ US5（接缝固化）→ US6（可观测）。
2. 每个 US 完成：独立测试绿 → 小步提交（代码/素材/文档分开，feat:/fix:/chore:/docs: 前缀）→ handoff 更新。
3. 真机数据在 US2 后首次采集；若 L1 的 P95 真机数据已满足体感，阶段二（帧流）可暂缓，否则按 research D12 跑 minicap/scrcpy 选型。

### 真机/授权边界

- 所有合成测试不依赖设备；benchmark 与 quickstart §4 需用户启动雷电并在场，execute 模式动作需显式授权。
- 单设备 ADB/工作台端口单例：worktree 并行编码可以，真机验收串行。

---

## Notes

- [P] = 不同文件且无未完成依赖；同文件任务不得标 [P]。
- 阈值（探针 tolerance=18、帧差网格 12×20/变化阈值、熔断 5 次/30s、门禁 30ms 预算/50ms 硬上限、stats 周期 30s）先用具名常量，调优依据 benchmark 数据，不提前进 config。
- 每个缺陷修复必须附带可重现该缺陷的合成测试（宪章 IV）。
- 提交前 `git status` 与 diff 审查，禁止 config 真实文件、凭据、logs/screenshots 入库。
