# 交接：US4 识别异常隔离、熔断与监测线程韧性

- 日期：2026-09-23
- 操作者：doubao
- 分支：feat/popup-realtime
- 对应 spec / issue：specs/007-popup-realtime-detection（US4，T029–T033）

## 本次目标

消除"单个弹窗识别故障拖垮全局"的单点风险：某弹窗 OCR/模板识别抛错时，只影响该弹窗本轮；监测线程不死、其余弹窗照常检出；连续失败熔断、冷却后自动恢复。

## 关键概念：识别故障 ≠ 处理失败

- **识别故障（US4 对象）**：判断弹窗在不在的代码抛错（OCR 引擎异常、素材损坏、配置错），是感知层故障，不代表弹窗关不掉。
- **处理失败（保持 fail-closed）**：弹窗在、但处理工作流点不掉 → 遮挡还在 → 由处理后验证闭环 / 超时停下等人工，US4 不放松。
- **硬契约**：熔断只作用于后台 full 轮询；动作前 fast 门禁无条件看画面、不被熔断致盲（物理保证遮挡时不发出点击）。

## 已完成（提交 272fe6b）

- `src/shengshu_bot/orchestration/interrupts.py`
  - 新增常量 `HEALTH_FAILURE_THRESHOLD=5`、`HEALTH_COOLDOWN_SECONDS=30.0`、`HEALTH_MAX_ERROR_LEN=300`。
  - 新增 `PopupHealth`（dataclass，每弹窗一条）：state=healthy/failing/circuit_open，`should_attempt`（熔断后冷却到期放行 half-open 一次）、`record_failure`（计数、发事件；half-open 再失败重置冷却）、`record_success`（恢复 healthy、发 popup-recovered）。
  - `PopupRecognizer` 增加 `clock`、`event_sink`、`self.health: dict`；新增 `_guarded_evaluate`：包 try/except，识别抛错只记该弹窗故障与事件、不外抛，本轮无异常则记健康。
  - `detect_tracks`：full 模式每弹窗先查熔断（未到期 → circuit_skipped++、skipped）；静止 idle / 分区帧差 sustain 路径与正常路径统一走 `_guarded_evaluate`；静止帧对"曾故障且 half-open 到期"的弹窗给一次试探以支持自愈。
  - OCR 锚点条件用 ast 白名单布尔求值（`validate_anchor_condition` / `evaluate_anchor_condition`，仅 accepted/matched/and/or/not/括号）替换 `eval`；删除重复 `import re`。
  - `load_interrupts` 加载期用 `validate_anchor_condition` 校验 OCR 锚点条件。
- `src/shengshu_bot/orchestration/popup_monitor.py`
  - 常量 `MONITOR_MAX_DEVICE_FAILURES=6`、`MONITOR_ERROR_BACKOFF_CAP=0.5`。
  - `_run` 区分：`DeviceError`（设备/帧源级，有限退避重试并上报，连续 6 次才 fail-closed 停止）与其他异常（识别级/未预期，不杀线程、退避后继续）；成功重置计数。
- `tests/test_recognizer_isolation.py`：新增 11 项（隔离 6 + 条件 2 + 线程 3）。

## 验证状态

- 后端 pytest：全量全绿（exit 0）。总数由 US4 前 503 → 514（+11）。
- 前端 build / vitest：未改前端，未跑。
- 真机验证：**未验证**。熔断/自愈/线程韧性为离线合成验证；真机 OCR 抽风、设备断连恢复的表现待真机确认。

## 事件与指标

- 新增事件：`popup-detect-error`、`popup-circuit-open`、`popup-recovered`（载荷 popup_id、error、consecutive_failures、total_failures）。
- 本期健康状态仅经事件与 stats 暴露，**未新增 HTTP 路由**；前端健康面板留待 US6。
- `last_error` 只保留可打印文本并截断，不含凭据 / 截图 base64 / 图像字节。

## 未完成与下一步（按优先级）

1. 真机验证 US4：人为制造 OCR 异常 / 设备断连恢复，确认线程存活、其余弹窗检出、自动恢复。
2. 推进 US5（T034–T036 帧源接缝）→ 阶段二接 minicap/scrcpy 常驻帧流（达到 30–100ms）。
3. US6（T037–T039 指标事件与前端面板）：届时把 popup-action-gated 纳入 workbench/debug.py 白名单并中文展示。
4. Final：T040 删死代码（含 popup_monitor 未使用的 `VisionError` import 可一并核）、T042 真机验收 + benchmark 回填、T044 建 MR。

## 给下一个 agent 的注意事项

- 工作区有大量用户在制品（assets/、任务文件、untracked anchors/ 等），严禁 add/改/提交；只 add 明确列出的本次文件。
- `test_accounts.py::test_account_store_redacts_and_rejects_duplicate_uuid` 为历史 flaky（随机密文 base64 偶含被误判子串），单独重跑可过，非本期引入。
- monitor 线程测试依赖真实退避时序，sleep 时长需 ≥ 失败次数 × 退避（已设 2.0s）。
- commit 中文长信息用 `git commit -F <UTF-8 文件>`。
