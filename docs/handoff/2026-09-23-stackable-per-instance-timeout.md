# 交接：stackable 同类堆叠弹窗单实例 timeout 不跨实例累计

- 日期：2026-09-23
- 操作者：doubao
- 分支：feat/popup-realtime
- 对应 spec / issue：specs/007-popup-realtime-detection（L1，stackable 分流的后续修正）

## 本次目标

修复 choose-serv 任务 21:13:03 的"弹窗处理超时"报错。账号初登时积压大量同类红包（normal-readpacket-draw，stackable=true），框架逐个领取，每个红包都正常，但累计耗时超过单实例 timeout（60s）后被误判 fail-closed，主任务 choose-serv 随之失败。

## 根因（框架层）

- stackable 弹窗在一次 `NestedPopupHandler._handle` 的 while 循环里逐个消除实例，但：
  1. `self.stack` 中该 key 的 `start`（append 于 `_handle` 入口）固定为**整批开始时间**，从不按实例重置；
  2. 旧 while 顶部用 `now - started > definition.timeout_seconds` 判断，也是**整批累计**。
- 于是单实例 timeout（60s，语义是"单个实例处理上限"）被当成"整批总时长"。每个实例 invoke（点红包、等 close、点 X、sleep）+ verify（settle 0.3s + fresh screenshot）约数秒，积压 N 个累计 >60s：
  - 处理工作流在 invoke 内部执行节点（click/sleep/wait-until）时经过 executor 的抢占 checkpoint → `_guard`，读到栈中整批 start，`now-start>60` 命中，向当前节点抛"弹窗处理超时"（这就是 node-failed 落在 sleep/click/wait-until 的原因）。
- 与 stackable 设计意图矛盾：stackable 本就为"积压很多、逐个消除"而设，整批应只受 chain_timeout（180s）与实例上限（STACKABLE_MAX_INSTANCES=50）约束。

## 已完成

- `src/shengshu_bot/orchestration/popup_handler.py`（提交 cb79d7f）：
  - while 顶部先做整批 chain_timeout 检查（stackable 与非 stackable 均适用）；
  - stackable 分支在每个新实例 invoke 前 `with self.lock: self.stack[-1]=(key,now)`，把该 key 的栈 start 重置为当前实例开始时间，使 invoke 内部节点 checkpoint 经 `_guard` 按**单实例**判 timeout；
  - 非 stackable 走 `elif now-started>timeout_seconds: break`，保持整批计时旧行为（C6：同 episode 3 次在 timeout 内）。
- `tests/test_nested_popups.py`（提交 cb79d7f）：新增 `test_stackable_popup_per_instance_timeout_is_not_cumulative`（20 实例、每实例 5s、累计 100s>60 但 <chain180，应全部成功；旧逻辑会在 60s 误杀）。

## 验证状态

- 后端 pytest：`uv run pytest` 全绿，503 passed（基线 502 + 本次新增 1）。
- 前端 build / vitest：本次未改前端，未跑。
- 真机验证：**未验证**。本次为离线框架修复 + 单测；积压红包整批领取的真机表现需用户重跑 choose-serv / 红包相关任务确认。

## 修复后的兜底语义

- 正常堆叠（每实例几秒）：不再被 60s 误杀，持续到清空，或触发 chain_timeout 180s / 实例上限 50。
- 单个实例真卡住（某红包 60s 处理不掉）：invoke 内 `_guard` 按实例判 60s 仍 fail-closed（正确）。
- 整批失控：chain_timeout 180s 或 50 实例兜底（正确）。

## 未完成与下一步（按优先级）

1. 真机重跑 choose-serv / 红包领取，确认积压红包可整批清空、不再误报超时。
2. "天天首充精打细算"带"下一封"的信封红包形态（见 screenshots/failures/20260923-211303-choose-serv-failed.png）当前工作流未覆盖——属素材/工作流侧，用户自管；需真机确认"下一封"是逐个领取还是仅翻信件。
3. 其他会同类堆叠的奖励弹窗（luckystar-redpacket、wedding-rp、rank-rush、reward-notice 等）如需逐个消除，可在工作台弹窗设置勾选「同类堆叠」。
4. spec 007 后续：US4（PopupHealth/熔断）→ US5（StreamFrameSource 常驻帧流）→ US6（指标事件与前端面板）。

## 给下一个 agent 的注意事项

- 工作区有大量用户在制品（assets/ 下多个 interrupt.yaml、任务文件、untracked anchors/ 等），严禁 add/改/提交；提交只 add 明确列出的本次文件。
- 不要代改 workflows.yaml（红包交互、OCR 点击 retry 用户自管）。
- commit 中文长信息用 `git commit -F <UTF-8 文件>`，避免 PowerShell 拆词。
- 日志为 gb18030 编码；大日志用 python 提取，勿直接 Grep 4MB+ 文件。
