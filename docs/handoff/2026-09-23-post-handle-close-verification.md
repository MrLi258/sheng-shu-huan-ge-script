# 交接：弹窗处理后关闭验证闭环（post-handle verification）

- 日期：2026-09-23
- 操作者：doubao
- 分支：feat/popup-realtime
- 对应 spec / issue：specs/007-popup-realtime-detection（L1 闭环缺陷修复，契约 C6）

## 本次目标

真机跑 get-account-uuid 时画面出现多个活动弹窗（reward-notice、跨国奇盒全屏、角色信息面板等），用户观察"多个 reward-notice 只处理了一个"，最终主任务报 OCR 识别错误、模拟器停在弹窗画面。要求定位根因并治本修复。

## 根因（框架级，非单个工作流问题）

`NestedPopupHandler._handle` 在弹窗处理工作流返回成功后**立即清状态、发 popup-finished(success)，从不 fresh 复核弹窗是否真关闭**。处理工作流的 success 只表示节点（点击关闭）跑完，不代表弹窗消失——坐标漂移、需点空白、关闭动画、多实例堆叠、点击节点 `on_error: skip-node` 都会造成"假成功"。

日志量化（42080 行）：

- **usable-items：popup-detected 674、queued 604、started 431、finished(success) 431，弹窗从头到尾没关掉**；每次"假成功"后状态被清，下一拍 monitor 重新走完整 detect→stable→queue→fresh-confirm→invoke（单轮几十~5000ms）。
- 该弹窗在工作线程/检测节拍上空转 431 轮，挤占全部检测与处理资源，使其他弹窗（跨国奇盒全屏、reward-notice 堆叠）无法及时处理、堆积漏检；主任务在弹窗未清时继续，OCR 在错误 UI 状态读到"知己"而非"挂机设置"而失败。
- 用户感知的"多个 reward-notice 只识别一个"，本质是检测节拍被关不掉的弹窗空转挤占。

两次失败截图（本地，不入库）：

- `screenshots/failures/20260923-000310-...png`：跨国奇盒全屏弹窗，关闭流程 click-setting-popup-close-btn-copy-3 模板 0/0。
- `screenshots/failures/20260923-001203-...png`：角色信息面板（点头像自开），OCR 找"挂机设置"读到"知己"。

## 已完成

- `_handle` 增加处理后关闭验证闭环（提交 SHA：9fada1e，改动范围：`src/shengshu_bot/orchestration/popup_handler.py`、`tests/test_nested_popups.py`）：
  1. invoke 后等待 `POST_HANDLE_SETTLE_SECONDS=0.3`（关闭动画），再 fresh screenshot + `detect((key,))` 复核（不传 differ，事件驱动完整检测）。
  2. 仍在场：同一次 episode、同一 stack 帧内重复 invoke→settle→复核，invoke 总次数至多 `POST_HANDLE_MAX_ATTEMPTS=3`（含首次）；重试期间 key 始终在 stack，monitor observe 不会重复入队。
  3. 每次重试前检查单弹窗 `timeout_seconds` 与 `chain_timeout_seconds`。
  4. 用尽仍在场：抛 `WorkflowError`、置 `automation_blocked`（fail-closed），经 drain/handle_request 发 popup-blocked-stage，不再无限空转、也不带未清弹窗继续主任务。
  5. 处理后 key 消失但出现别的弹窗：本弹窗算成功，新弹窗由后续 `_drain` 处理（嵌套语义不变）。
- 新增 3 个测试：首次即关闭 / 重试至关闭 / 始终不关闭 fail-closed。
- 契约新增 C6（随本次 docs 提交）：`specs/007-popup-realtime-detection/contracts/pipeline-and-gate.md`。

### 追加：区分假成功与同类堆叠（stackable）

首轮修复后真机再报错：红包领取（normal-readpacket-draw）在账号初登时会**同类堆叠多个**，一次工作流只领一个、点 X 关掉后下一个红包立刻弹出（同 id），这是正常的，却被"3 次上限"误判 fail-closed，导致 input-login 等任务失败（日志 43674 `已尝试 3 次仍未关闭`）。

- `PopupDefinition` 新增 `stackable: bool=False`，load_interrupts 解析并校验（提交 SHA：528bcd8，范围：`interrupts.py`、`popup_handler.py`、`tests/test_nested_popups.py`）。
- `_handle` 复核循环按属性分流：stackable=true 持续处理到清空、上限 `STACKABLE_MAX_INSTANCES=50`；stackable=false 维持 3 次假成功上限；两者都受 popup/chain timeout 兜底。
- 新增 2 个测试（6 实例全部清空 / 无限实例超 50 上限 fail-closed）。
- normal-readpacket-draw 标记 `stackable: true`（提交 SHA：ba792ef，范围：该弹窗 interrupt.yaml）。
- 工作台弹窗设置面板已支持直接勾选 stackable（提交 SHA：6d835a1，范围：`popup_documents.py`、`web/src/DocumentControls.tsx` 与其测试、`workbench/static/` 构建产物）；前端组件测试 6 项通过。

## 验证状态

- 后端 pytest：**502 passed**（基线 497 + 关闭验证 3 + stackable 2），全绿；命令 `uv run pytest -p no:cacheprovider -p no:warnings -q`。
- 前端 build / vitest：本次未碰前端，无需构建。
- 真机验证：**未验证**。需重点回归：①处理工作流"假成功"时能否在 3 次内 fail-closed、不再对同一弹窗空转；②多弹窗堆叠下检测节拍不再被单个弹窗占满。
- 未验证项不得声称通过。

## 未完成与下一步（按优先级）

1. 真机回归本闭环（execute，需用户在场、ADB 串行），重点验证红包堆叠能逐个领完、假成功能 fail-closed。
2. 其他会同类堆叠的红包/奖励弹窗（luckystar-redpacket、wedding-rp、rank-rush 等）需在各自 interrupt.yaml 加 `stackable: true`；luckystar-redpacket/interrupt.yaml 当前是用户在制品，未代改。
3. usable-items 处理工作流为何 431 次都关不掉（outside-close 坐标/阈值失效、是否需点空白、是否大量堆叠）——属素材/工作流，用户自管；框架现在保证"假成功可被发现并 fail-closed"。
4. "跨国奇盒"全屏弹窗、"角色信息面板"是否注册为可自动处理 interrupt（当前恢复流程不认）——需用户补素材/注册，本次未代做。
5. 后续 US4（PopupHealth/熔断、monitor 异常不自杀、逐弹窗 OCR 隔离、删死代码）→ US5（StreamFrameSource 常驻帧流）→ US6（指标面板）。

## 决策记录

- 选"处理后 fresh 复核 + 同 episode 有限重试 + fail-closed"，否决"继续相信工作流 success"与"无限重试"：前者是本次根因，后者等价于 usable-items 的 431 次空转。
- 重试放在同一 stack 帧而非"清状态等下一拍重检"：避免每轮重复完整 detect/stable/confirm 的高成本，且 stack 天然阻止 monitor 重复入队。
- settle 放在 invoke 之后、verify 之前：每次 invoke 都以"最近一次确认在场"为前提，避免对已自行关闭的弹窗误点。
- 常量先具名（3 次 / 0.3s），benchmark 后再决定是否进 config。
- 堆叠用显式 `stackable` 字段而非靠帧差猜"是否同一实例"：固定锚点刻意选稳定特征、无法可靠反映"消一个、出下一个"，显式声明最可靠可测；再用实例硬上限（50）+ chain_timeout 兜底，防异常无限堆叠失控。

## 给下一个 agent 的注意事项

- 工作区有大量**用户在制品**（assets/ 下 equipment-inventory-full-notice、多个 interrupt.yaml、get-account-uuid/draw-reward 等任务文件、untracked 的 anchors/ 与 character-equ-sort/），**严禁 add/改/提交**；只 add 本次明确列出的文件。
- 不替用户改 workflows.yaml / OCR 点击配方（retry、飘字遮挡等用户自行处理）。
- 根目录临时分析脚本已删除，勿再入库。
- 合成 harness 中弹窗处理工作流末尾节点（a3/b6/c7）会 discard active 对应 id，故处理后 verify 为空、不触发重试，属预期；test_same_popup（layers 堆叠）由闭环在同 episode 内处理两层，seen 序列保持 ['a1','a2','a3']×2。
