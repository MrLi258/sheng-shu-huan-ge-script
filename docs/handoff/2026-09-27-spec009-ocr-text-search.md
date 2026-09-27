# 交接：spec009 OCR 找字（ocr-search 节点）

- 日期：2026-09-27
- 操作者：doubao
- 分支：feat/ocr-text-search（基于 main，尚未推送/未开 MR）
- 对应 spec：specs/009-ocr-text-search/

## 本次目标

让 OCR（实际 OCR + regex 协同）像 template 那样拥有搜索区域：在较大搜索区域内检测多个文字块、逐块识别并用 regex 匹配，返回命中文字块（一个或多个）的整屏矩形与命名捕获组，命中块可直接被 click 消费。

- US1（P1）：搜索区域内按正则定位文字块。
- US2（P2）：点击命中块前做 OCR 复核。
- US3（P3）：工作台前端采集与设备实时测试。

## 已完成

- US1 后端（提交 e792695）：
  - `vision.py` MatchResult 新增 `source`（默认 template）。
  - `ocr/service.py` 新增 `OcrBox`、协议 `detect_boxes`、Fixed/Rapid 实现（区域裁剪、预处理、四点转轴对齐矩形、scale 与区域原点换算回整屏、置信度过滤）。
  - `descriptors.py` 新增 ocr-search 描述符与 search-region/selection schema、retry、examples。
  - `loader.py` retry 集合与 ocr-search 专项校验（search_region、配方存在性且 parent=root/ocr、须含 ocr+regex、正则编译、命名组、输出变量类型）。
  - `executor.py` ocr-search 执行分支。
- US2 后端（提交 b676aa8）：抽取配方缓存/取屏/区域裁剪/区域内匹配辅助；`_candidate` 按 `source=="ocr"` 分流，跨帧时在原框外扩边距重新检测+正则复核（relocalize 在半径内重定位），缺失 fail-closed；模板块维持原阈值复核。
- US3（提交 7ae4ac1 源码、166d6262 static）：
  - 后端新增 `POST /api/v1/capture/ocr-search-test`：检测全部文字块、逐块正则、灰/绿框标注，走共享帧源、color_filter 取无损帧。
  - 前端新增 `OcrSearchEditor.tsx`（配方/搜索区域/候选排序序号/命名组绑定/设备实时测试），App.tsx 接入（含 retry 集合与通用字段过滤），style.css 补样式。
- 文档（提交 1d679f0）：`docs/ocr-text-search.md`。
- quickstart 真机状态已回填（本次随 handoff 一起提交）。

## 验证状态

- 后端 pytest：**全量全绿**（含 tests/test_ocr_detect.py 6 例、test_ocr_search_node.py 8 例、test_ocr_match_click.py 5 例）。
- 前端 vitest：**全绿**（原 100 例 + 新增 OcrSearchEditor 2 例）。
- 前端 build：`pnpm build`（tsc -b + vite）通过，static 产物已提交。
- 真机验证：**未验证**。quickstart 第 2/3 节（底部导航「锻造」只读定位与 dry-run→confirm→execute 点击闭环）需用户在可控真机执行后回填；回填前不声称真机点击闭环通过。

## 未完成与下一步（按优先级）

1. 用户真机验收 quickstart 第 2/3 节并回填状态（接手位置：specs/009-ocr-text-search/quickstart.md）。
2. 验收通过后推送 feat/ocr-text-search 并开 MR 到 main（推送前先用 agent workspace 的 check_mrs.py 核实 MR 状态）。
3. MR !8（feat/fallback-policy-switch，16c4708）仍 open，等待评审/合并。
4. spec008 工作流侧效率项 L1–L5（docs/performance-tuning.md）未做。
5. det/rec 分离调用（整屏约可再快 40%，收益对极宽扁条带不稳定）列为后续可选优化。

## 决策记录

- 形态选 A：新增单一 `ocr-search` 节点（否决多节点组合/改造旧 ocr），与业界一致（MaaFramework OCRer 在 ROI 内检测+识别+按期望文本匹配后返回框点击；PaddleOCR 检测返回多框坐标+文本+分数）。
- 采用可预测的一体方案（预处理后整区域检测+识别）；性能实测（纯 CPU、已预热墙钟）：小 ~0.35s / 中 ~0.83s / 大（整屏）~1.3s。det/rec 分离整屏快约 40% 但极宽扁条带反而更慢、收益不稳定，故本期不做。
- 不新增变量类型，命中块复用 match/match-list；同帧紧邻点击跳过复核，跨帧才强制 OCR 复核（fail-closed）。
- 颜色敏感 OCR（color_filter）按需取无损 screencap，与运行时 OCR 节点一致。

## 给下一个 agent 的注意事项

- server.py / App.tsx 体量大、无法整体 Read，Edit 工具会被拒；改用 Python 脚本以 `open(..., newline="")` 读写、保留 CRLF 与 UTF-8 无 BOM、做唯一锚点替换（范式见 agent workspace 的 insert_ocr_search_api.py / wire_app_ocr_search.py）。
- Gitee 合并 MR 删源分支后，push 同名分支会重建分支、新提交不进已 merged MR 也不进 main，必须新开 MR；开 MR 前用 check_mrs.py 核实。
- 提交用显式路径、中文信息用 -F 文件，勿 git add .；根目录未跟踪诊断文件（_diag_*/_scan*/_m_out.txt、artifacts/）非本轮创建，勿删勿提交，待用户确认。
- 5556 设备若在跑任务保持严格只读；真机验收单台串行。
- stash@{0}（wip-tasks-interrupts-while-validating-fallback）保留勿丢。
