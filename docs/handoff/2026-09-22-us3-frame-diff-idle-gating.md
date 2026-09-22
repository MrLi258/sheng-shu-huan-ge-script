# 交接：US3 静止画面近乎零成本（帧差门控 + OCR 二级化）

- 日期：2026-09-22
- 操作者：doubao
- 分支：feat/popup-realtime
- 对应 spec：specs/007-popup-realtime-detection（US3，T023–T028）

## 本次目标

弹窗数量增多后，后台 monitor 每轮对全部弹窗做全量模板匹配 + OCR，静止画面也付出完整检测成本，挤占节拍导致弹窗出现后检测不及时。US3 让静止画面近乎零成本：全局静止直接返回、非静止只检测锚点区域发生变化的弹窗，并把 OCR 降级为"廉价模板探针命中后才执行"的二级判定（SC-003：静止检测 CPU 降 ≥90%）。

## 已完成（代码已就位、全量绿，**截至写本文尚未提交**）

- `src/shengshu_bot/frame.py`：新增 `FrameDiffer`/`FrameDiff` 与具名常量。12×20 灰度网格（720×1280 下每格 60×64），逐格统计灰度差 >25 的像素占比，>2% 判该格变化；全局变化格占比 <3% 判 `is_idle`；首帧/尺寸切换按"非静止、全格变化"处理避免启动漏检；`region_changed(NormalizedRegion)` 支持分区门控。
- `src/shengshu_bot/orchestration/interrupts.py`：
  - 新增 `DetectionStats`（rounds/idle_skips/region_skips/probe_rejects/template_matches/ocr_runs/circuit_skipped[US4 预留]/detected_total）；`probe_rejects` 改为转发 stats 的 property（benchmark_capture.py 仍可读）。
  - `detect(screen, definitions, enabled, *, mode="full", frame_revision=-1, differ=None)` 分级流水线：`differ.update` → 全局静止返回 [] → 逐弹窗"所有锚点 region 都未变则整组跳过" → 探针 → 模板（缓存）→ OCR。
  - **锚点按"模板在前、OCR 在后"重排评估**（稳定排序，index 仍取原索引的 probe/region）：无弹窗时模板探针先短路、绝不触达 OCR，且与 yaml 中锚点书写顺序无关（工作台 UI 总把 OCR 锚点排在前）。
- `src/shengshu_bot/orchestration/popup_monitor.py`：monitor 拥有独立 `FrameDiffer`（构造可注入 `differ=`），后台 full 检测传入 differ；handler 的 fresh-screenshot 复核、主动 drain、action_gate fast 检测**都不传 differ**——事件驱动检测必须出结果，且 FrameDiffer 不跨线程共享（data-model §11）。
- 测试（新增 22 个，全量 463→485 全绿）：
  - `tests/test_frame_differ.py`（新，8）：首帧非静止、相同帧静止、±10 噪声不误触发、局部贴块 region_changed 边界、单格/全局阈值边界、尺寸切换。
  - `tests/test_recognizer_pipeline.py`（新，14）：静止零模板/零 OCR、无 differ 保持旧行为、模板不中零 OCR、模板中+文字匹配检出、同族文字不符不检出、弹窗静止第二帧 idle、变化在锚点区外被分区跳过、all/any、priority；另含 4 个真实素材参数化用例（auction-notice / elf-equipment-full-notice / star-core-full-notice / smelt-low-equip：黑帧零 OCR、贴真实 gate 图检出）。
  - `tests/test_nested_popups.py`：`test_real_star_core_recipe_runtime_matching` 随二级化更新（star-core 已改为 [OCR,模板] all，黑帧模板不在场须零 OCR 不检出，贴 gate 图才检出）。
  - `tests/test_monitor_shared_frame.py`：stub recognizer.detect 签名补 `differ=None`。

## 验证状态

- 后端 pytest：**485 passed**（`uv run pytest -p no:cacheprovider -p no:warnings -q`），零失败零回归。
- 前端 build / vitest：US3 不碰前端，未跑（无需 build）。
- 真机验证：**未验证**。帧差阈值（网格 12×20、灰度差 25、单格 2%、全局 3%）与 gate 模板阈值 0.97 均为合成口径，待 T042 真机五场景 + benchmark 回填。
- 合成微基准（黑帧、真实 RapidOCR，仅作开发期佐证，非真机数据）：静止帧 detect ≈ **4.55ms**（OCR/模板增量均 0），活动帧全量 ≈ 1258ms（每轮 3 次真实 OCR），静止相对活动耗时降约 **99.6%**；FrameDiffer.update 单次 ≈ 6.6ms。活动帧 OCR 已从 7 次降到 3 次（4 个带 gate 的弹窗被探针拦在 OCR 前）。

## 未完成与下一步（按优先级）

1. **提交边界待用户确认（见下"待确认"），确认后再分提交并推送**。
2. 仍有 3 个纯 OCR 弹窗待真机采非文字 gate 图（T027 未完，不得伪造）：`equipment-inventory-full-notice`、`inventory-full-notice`、`knowledge-answer`。补齐前活动帧每轮仍对这 3 个各跑 1 次 OCR；补图后 `test_recognizer_pipeline.REAL_TWO_STAGE_POPUPS` 与 tasks T027 一并更新。
3. US4（T029–T033）：PopupHealth/熔断、逐弹窗异常隔离、monitor 不再自杀、白名单替换 eval、删重复 `import re`。
4. US5（T034–T036）帧源契约 + StreamFrameSource 预留；US6（T037–T039）指标事件与前端面板；Final T040–T044。
5. 真机：quickstart §4 五场景、§3 benchmark 静止/动态/竞争三组数据回填 benchmark-baseline.md。

## 待用户确认（用户在工作区并行用工作台补了素材，属用户在制品，未擅自提交/重构）

- **chain_timeout 疑似误删**：给 elf-equipment-full-notice 加 gate 模板时 `chain_timeout_seconds: 600` 被删掉，会回落到默认 180s，长嵌套链可能被误判超时；auction-notice / star-core 删的是 180（=默认值，无影响）。是否恢复 elf 为 600？
- 新弹窗 `assets/interrupts/smelt-low-equip/`（熔炼低级装备，gate+OCR+处理动作完整）：US3 的真实素材参数化测试已引用它，建议随 US3 提交；确认是否纳入本 MR。
- 新任务 `assets/tasks/character-equ-sort/`（装备锻造/合并，与本 spec 无关）：建议用户单独提交、不进本 MR。
- 用户补的 gate 图（auction-notic-gate-anchor.png 等，注意 auction 文件名少个 e 但与 yaml 一致可正常加载）截的是**标题条、含文字、与 OCR 区高度重叠**：功能正确（无弹窗零 OCR 已验证），但模板本身随文字变化、无法同族共用底板。若希望"一张底板模板 + 各自 OCR 区分文字"，后续应改截不含文字的底板/关闭钮/图标。非阻塞。

## 决策记录

- **帧差只属于 monitor 线程**：工作线程的复核/drain/fast 门禁是事件驱动、必须出结果，绝不允许被 idle 跳过，也不与 monitor 共享 differ（无锁、无跨线程状态），从结构上杜绝竞态。
- **顺序无关的锚点重排**而非要求手工调 yaml：detect 内部对每弹窗按"非 OCR 模板锚点优先、OCR 锚点最后"稳定排序评估，all/any 聚合只看命中集合（min/max confidence 与顺序无关），因此工作台 UI 把 OCR 排在前也不影响省 OCR。
- 阈值先用具名常量（frame.py 顶部 FRAME_DIFF_*），benchmark 真机数据出来后再决定是否进 config。
- FrameDiffer 用 BGR 加权亮度（0.114/0.587/0.299）；6.6ms 主要来自全图 float32 转换，后续若要压可改 cv2.cvtColor(BGR2GRAY)，当前相对检测成本可忽略，未提前优化。

## 给下一个 agent 的注意事项

- 工作区当前混有 assistant 的 US3 代码与用户的素材在制品，任何 `git stash/checkout/clean` 前必须先区分，避免波及用户未保存的补图/新弹窗/新任务。
- Edit/Write 工具要求目标文件先被一次完整（不带 offset/limit）Read 覆盖，分段读会报 "File has not been read yet"。
- PowerShell 复杂管道/here-string/Select-String 常吞 stdout；git 与 pytest 长命令用 run_in_background + TaskOutput；查文件优先 Glob/Grep/Read（Glob 不支持 `{a,b}` brace，需分开）。
- TemplateSpec 字段是 `.file`（不是 template_path）；NormalizedRegion.pixels(w,h) 用 floor/ceil，与原 PixelRegion 可能差 1px，贴合成图贴 region 左上角即可命中。
- 根目录临时脚本（_diag_*.py/_bench_*.py）用完即删，勿入库；提交前 git status 审查，config/凭据/logs/screenshots/.history 不入库。
