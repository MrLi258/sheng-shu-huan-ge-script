# 交接：静止帧候选维持（修复帧差门控 × stable_hits 漏检）

- 日期：2026-09-22
- 操作者：doubao
- 分支：feat/popup-realtime
- 对应 spec / issue：specs/007-popup-realtime-detection（US3 正确性回归修正，不占新任务编号）

## 本次目标

真机跑 draw-reward-from-email 时，"提示：您的背包已满，请及时清理"弹窗（equipment-inventory-full-notice，含 OCR 锚点、stable_hits=2）清晰停留在屏幕上却整轮不被抢占，任务一路走到一键删除节点模板 0/0 失败（失败截图 screenshots/failures/20260922-223812-*.png）。需定位并从根本修复，且不回退 US3 的静止帧省 CPU 收益。

## 根因（离线复现确证）

素材与阈值完全正常（失败截图上 gate 模板 match=1.0、OCR confidence=1.000）。问题是 US3 两个机制互相冲突：

1. `PopupRecognizer.detect` 在传入 differ 时，全局静止（FrameDiffer.is_idle）直接 `return []`；非静止但某弹窗所有 anchor_regions 未变也整组跳过。
2. `NestedPopupHandler.observe` 每轮用 `seen = {本轮 found 的 id}`，凡不在 seen 的已记录 key 立即清空 hits/episodes/pending；stable_hits=2 要求连续两轮 found。
3. 弹窗是**静态 UI**：弹出当帧命中 hits=1，第二拍画面静止被 idle 短路返回空 → observe 清空 hits，计数永远在 1/0 之间，永不进 episodes/pending、永不抢占。22:09 同弹窗曾被检出，是当时领取奖励飘字持续扰动画面、连续两拍非 idle 侥幸凑够 2。

精确受影响面：**uses_ocr=True 且 stable_hits≥2 且弹出后静止**的弹窗（恰是 OCR 二级化那批；加 gate 模板不改变 uses_ocr 标志）。纯模板弹窗走动作前 action_gate 的 fast 通道（不传 differ、_instant_queue 豁免 stable 直接入队），不受影响；fast 通道整体跳过 uses_ocr 弹窗，所以 OCR 弹窗只能靠后台 monitor，正中死结。

## 已完成（根本修法：三态区分 + 候选维持）

把"没评估"和"评估了没命中"分开，静止帧对"已命中未稳定"的候选做廉价在场维持以凑齐 stable：

- `orchestration/interrupts.py`
  - 新增 `detect_tracks(..., sustain_ids=()) -> (found, skipped)`；`detect(...)` 改为薄包装（sustain_ids=()、丢弃 skipped），工作线程复核 / drain 扫描 / action_gate fast / benchmark 签名与行为不变。
  - 抽出 `_evaluate_popup(screen, d, *, allow_ocr, frame_revision)`：锚点仍"模板在前 OCR 在后"排序；`allow_ocr=False` 跳过 OCR 锚点，all 模式只要求模板锚点全部命中；探针 reject / 模板缺失短路、stats 计数语义保持。
  - idle 短路与 region 未变跳过处：id ∈ sustain_ids 则维持评估——有模板锚点 `allow_ocr=False`（只探针+模板 gate，零 OCR）；纯 OCR 弹窗 `allow_ocr=True`（兜底 OCR，正确性优先，仅候选期、数量少）。维持命中进 found；维持未命中保守进 skipped（不清零，靠变化帧完整检测与 _handle 的 fresh-screenshot 复核 popup-stale-discarded 兜底防误报）。非 sustain 弹窗真跳过进 skipped，idle_skips/region_skips 计数照旧。
  - 新增 `_finalize`（priority 排序 + detected_total 计数，含维持命中）。
- `orchestration/popup_handler.py`
  - `observe(found, skipped=())`：清除条件改为 key 既不在 found 也不在 skipped 才清 hits/episodes/pending；found 处理不变。不传 skipped（工作线程路径，默认空）保持"未命中即清空"旧行为。
  - 新增 `sustain_ids()`：持锁返回 `hits≥1 且不在 episodes 且不在处理栈` 的 id（待稳定候选）。
- `orchestration/popup_monitor.py`：`__init__` 加 `sustain_provider=None`；_run 每拍 `sustain = sustain_provider() or ()`，改调 `detect_tracks(..., sustain_ids=sustain)` 得 `(found, skipped)`，再 `observe(found, skipped)`；无 observe 的 arbiter 直提路径用 found。
- 三处装配传 `sustain_provider=nested.sustain_ids`：`workbench/daemon.py`、`workbench/runs.py`（_with_popup_handler 与 RunManager.work 两处）。
- 测试（TDD，先红后绿）：
  - tests/test_recognizer_pipeline.py：静止帧 gate 候选维持且不重复 OCR、纯 OCR 候选兜底 OCR、detect() 旧 list 返回向后兼容。
  - tests/test_nested_popups.py：observe skipped 保持候选并由维持命中凑齐 stable、observe 默认 skipped 空保持旧清空。
  - tests/test_monitor_shared_frame.py：monitor 每拍把 sustain_provider 结果传入 detect_tracks（RecordingRecognizer 升级为 detect_tracks）。
- 文档：data-model.md 新增 §4.1（sustain 三态）、更新 §8/§11；contracts/pipeline-and-gate.md 更新 C2（detect_tracks 签名、sustain/skipped 不变量、静止帧语义）。

## 验证状态

- 后端 pytest：**全绿**，491 → 497（新增 6 个测试函数）；命令 `uv run pytest -p no:cacheprovider -p no:warnings -q`。
- 前端 build / vitest：本次不碰 web/，未跑（无前端改动；US1/2/3 已确认无需前端配合）。
- 真机验证：**未验证**。需用户在场 execute 串行回归，重点：干净静止的含 OCR 弹窗（背包满等）能否在 1–2 拍内被抢占；静止 CPU 是否几乎不涨（预期只对候选跑 gate）。
- 未验证项不得声称通过。

## 未完成与下一步（按优先级）

1. 真机回归本修复（quickstart §4 场景），确认 equipment-inventory-full-notice 静止停留时被抢占；观察静止 CPU。
2. 用户补齐 3 个纯 OCR 弹窗 gate 图：equipment-inventory-full-notice（工作区已补 anchors/template-anchor.png，未提交）、inventory-full-notice、knowledge-answer；补齐后加入 tests/test_recognizer_pipeline.py 的 REAL_TWO_STAGE_POPUPS 并更新 tasks.md T027。
3. 问题1（处理工作流"前往整理"按钮被飘字遮挡 OCR 0.788<0.8）由用户自行在工作流修（retry/阈值），不要代改 workflows.yaml / ocr/deal-btn.yaml。
4. US4（PopupHealth/熔断、monitor 异常不自杀、逐弹窗 OCR 隔离、白名单替换 eval、删 interrupts.py 重复 import re 与 popup_handler.py 末尾死代码 PopupHandler）→ US5（StreamFrameSource 常驻帧流）→ US6（指标事件+前端面板）→ Final（T040–T044）。

## 决策记录

- 选"三态 + 候选维持"而非"对所有弹窗静止帧也全量评估"：后者直接抹掉 US3 静止省 99% CPU 的收益；维持只对极少数（通常 0–1 个）待稳定候选跑廉价 gate，静止成本几乎不增。
- 有模板 gate 的候选维持只跑模板（零 OCR）：身份已在变化沿由 OCR 确认过，静止期只需证明"底板/标题条还在"；纯 OCR 弹窗无 gate 可借，正确性优先才兜底 OCR。
- 维持未命中归 skipped 而非 found 消失：保守保持，交给下一变化帧与动作前 fresh 复核裁决，避免静态 UI 因单帧抖动被误清。
- detect() 保留旧签名返回 list：工作线程/fast/benchmark 多处调用，事件驱动检测本就必须出完整结果、不需要门控维持，避免无谓改签名。

## 给下一个 agent 的注意事项

- **用户在制品，严禁 add / 提交 / 修改**：`assets/interrupts/equipment-inventory-full-notice/**`（含未跟踪 anchors/template-anchor.png、interrupt.yaml、workflows.* 、ocr/deal-btn.yaml）、`assets/tasks/draw-reward-from-email/**`、未跟踪 `assets/tasks/character-equ-sort/`。
- 不入库：config 真实配置/凭据、account-completion-state.json、logs/、screenshots/、.history/、assets/.trash/、web/dist-*、根目录临时 _*.py/_*.txt。
- 提交只含本次 4 个 src（interrupts/popup_handler/popup_monitor + daemon/runs 共 5 个文件）、3 个测试、spec 007 文档与本 handoff；fix: 前缀，代码与文档分开提交。
- Edit/Write 要求目标文件先被一次**完整**（不带 offset/limit）Read 覆盖，否则报 "File has not been read yet"。
- 真机/ADB/工作台端口单例，多工作区并行写代码可以，真机验收必须串行；execute 需用户在场授权。
