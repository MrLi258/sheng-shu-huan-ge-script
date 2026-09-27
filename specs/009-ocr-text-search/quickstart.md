# Quickstart: OCR 找字验证

用于证明本特性端到端有效。优先自动化验证，再做一次可控的真机验证；真机场景选用**稳定、可重复进入**的界面，避免依赖不可控弹窗。

## 前置

- 已 `uv sync --extra dev --extra ocr --extra workbench`
- 设备：实验机 emulator-5554（用户的 5556 若在跑任务则保持只读，勿占用）
- 启动工作台：`uv run shengshu-bot workbench`

## 1. 自动化验证（必过）

```powershell
# 新增测试
uv run pytest tests/test_ocr_detect.py tests/test_ocr_search_node.py tests/test_ocr_match_click.py -v
# 全量回归（合并门槛）
uv run pytest
# 前端
cd web; pnpm test; pnpm build; cd ..
```

预期：后端全绿、前端测试与构建通过；新增测试至少覆盖——
- 多框解析与坐标 `/scale + 偏移` 换算正确（scale=2、带偏移、边界）；
- 命中 / 未命中、排序 / 索引、match-list、置信度过滤、捕获组与 default、retry；
- 命中块点击前的 OCR 复核通过才点击、禁区拦截、负向不点击。

## 2. 真机只读定位验证（工作台识别测试，不产生点击）

选用稳定界面：主界面底部导航（如「英雄 / 背包 / 锻造」），其文字清晰、位置固定，便于核对坐标。

1. 新建 OCR 配方（如 `nav-forge`）：regex `pattern: 锻造`，预处理用默认（grayscale + scale 2）。
2. 新建 `ocr-search` 节点：`recipe: nav-forge`，搜索区域画一个**覆盖整个底部导航栏**的大区域（明显大于「锻造」单块）。
3. 执行识别测试（测试即运行）。

预期：
- 返回搜索区域内多个文字块（英雄/背包/锻造等）；
- 仅「锻造」块 `matched=true`，命中块 bounds 与界面上「锻造」文字**视觉对齐**（叠加框不偏移）；
- `matched_output=true`。

## 3. 真机点击闭环（dry-run → confirm → execute）

1. 在 ocr-search 后接 `click`，`target.variable` 选 ocr-search 的 output（命中 match）。
2. `--execution-mode dry-run`：查看 action-proposed 的点，应落在「锻造」块中心，且不在禁区。
3. `confirm`：确认后执行；点击前应看到一次 fresh 的「OCR + 正则」复核通过。
4. `execute`：实际点击，应进入锻造/装备相关界面。

预期：点对目标、状态按预期切换；点击前复核未通过或命中禁区时不点击并给出明确状态。

## 4. 负向与多目标场景

- **不存在文字**：pattern 改为界面中不存在的文字（如 `不存在按钮XYZ`）→ `matched_output=false`、match 输出为 null、不发生点击。
- **多同类项 + index**：在含多个同类文字的列表（如多个「领取」）给大搜索区域，验证按 order 排序后用 selection.index 选中目标块；输出为 match-list 时返回全部命中。
- **低置信度过滤**：调低/调高场景或阈值，验证低于 minimum_confidence 的块被过滤。

## 判定标准

- 命中块位置与实际文字对齐（点击可达），真机点击成功进入目标；
- 负向场景零误点击；
- 全量 pytest 与前端 build 通过，现有任务行为不变（达到 spec 的 SC-001..SC-005）。

## 真机验证状态记录

> 实现完成后在此如实标注：哪些场景已由真机验证、哪些仅自动化验证；未验证不得声称通过。

**自动化验证（已完成，2026-09-27）**

- 后端全量 `pytest` 全绿（含 test_ocr_detect / test_ocr_search_node / test_ocr_match_click）。
- 前端 `pnpm test` 全部用例（含新增 OcrSearchEditor）通过；`pnpm build` 通过并已提交 static 产物。

**真机验证（未完成）**

- 第 2 节（只读定位底部导航「锻造」）与第 3 节（dry-run → confirm → execute 点击闭环）需在可控真机上执行后回填；回填前不声称真机点击闭环已通过。
