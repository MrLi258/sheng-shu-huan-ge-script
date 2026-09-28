# 交接：修复 ocr-search 测试搜索报错 + 模板识别页 OCR 双区域显示/编辑

- 日期：2026-09-28
- 分支：`feat/ocr-text-search`（spec009 后续体验修复）
- 状态：代码已本地提交，**未 push、未开 MR**；真机测试搜索与双区域编辑待用户验收。

## 目标（用户反馈的两个工作台问题）

1. OcrSearchEditor 点「在设备当前画面测试搜索」报错：
   `OCR 检测失败: The truth value of an array with more than one element is ambiguous. Use a.any() or a.all()`。
2. 「模板识别」页选 OCR 素材：画面只显示一个橙色识别区，显示不了搜索区；「允许编辑框选」打开后也无法分别调节识别区与搜索区（OCR 模式下框选编辑类型/搜索区域下拉全被禁用）。

## 根因（已实证，非臆测）

- 环境安装的是 **RapidOCR 3.9.2**。`RapidOCR()(img)` 返回 `rapidocr.utils.output.RapidOCROutput`：
  - 有结果时 `boxes` 是**多元素 numpy.ndarray**（float32，N×4×2），`txts`/`scores` 是 tuple；无结果时为 None/空。
- 问题①：`RapidOcrService.detect_boxes`（service.py 原行135）写的是 `if not boxes: return []`，对多元素 ndarray 求布尔值即抛 ambiguous；`txts = ... or []`、`scores = ... or []` 同属隐患。
- 问题②：Recognize 组件只读/显示/编辑单一 `settings.region`（OCR 识别小区域），完全没读取上一轮新增的配方顶层 `search_region`，也没有分别编辑两个区域的入口；后端 list 不带出 `search_region`、ocr-parameters 不接受该字段。

## 改动文件

后端：
- `src/shengshu_bot/ocr/service.py`
  - `detect_boxes`：判空改为 `boxes is None or len(boxes)==0`（禁止 `if not boxes`）；txts/scores 不再用 `or []`，循环内取值加 `is not None` 与长度守卫。
- `src/shengshu_bot/workbench/assets.py`
  - `list`：OCR 配方项额外带出 `recipe['search_region']=recipe_raw.get('search_region')`。
  - `ocr-parameters`：parameters 白名单新增 `search_region`；值为 `None` 时删除配方顶层字段，值为 `{x,y,width,height}` 时写回（校验键名与整数）。

前端：
- `web/src/Modules.tsx`（仅 `export function Recognize`，未动另一套旧内部实现）
  - `RecognitionSettings` 新增 `searchRegion`；`recognitionSettings` 从 `target.recipe.search_region` 初始化。
  - 新增 OCR 编辑部位状态 `ocrPart: 'region'|'search'`。
  - 框选编辑：OCR 模式放开类型下拉（调整识别区域（橙）/调整搜索区域（蓝）），`endGeometry` 按部位写 `region` 或 `searchRegion`。
  - 图片 overlay：OCR 模式同时绘制橙色识别框与蓝色虚线搜索框，拖动中高亮当前编辑框。
  - 保存：ocr-parameters 携带 `search_region`；`geometryChanged`/`hasChanges` 把 searchRegion 变更纳入；切换目标、恢复区域时重置 `ocrPart`。
- `src/shengshu_bot/workbench/static/`：已重新 build 提交。

测试 / 文档：
- `tests/test_asset_management.py`：新增 `test_ocr_recipe_search_region_roundtrip`（采集建配方 → list 带出 → ocr-parameters 写/删 search_region，含落盘断言）。
- `docs/ocr-text-search.md`：第 6 节新增第 7 点，说明模板识别页双区域微调。

## 验证

- 后端 `uv run pytest -q`：**全绿**（631，含新增用例；仅 starlette/httpx 弃用与 .pytest_cache 权限警告，与改动无关）。
- 前端 `pnpm build`（tsc + vite）通过；`pnpm test --run`：**102 passed**（24 文件，含 Recognize.test.tsx）。
- 问题①验证脚本（agent workspace，不提交）`verify_detect_boxes.py`：整屏检测 30 块、底部 300px 条带 7 块，坐标断言通过。
- 问题②端到端由 `test_ocr_recipe_search_region_roundtrip` 覆盖，通过。
- **真机验收（待用户执行）**：
  1. OcrSearchEditor「在设备当前画面测试搜索」不再报 ambiguous，能显示命中块；
  2. 模板识别页选带搜索区的 OCR 素材，勾选「允许编辑框选」后能同时看到橙/蓝两框，切换类型分别拖动、生成预览并保存，重开后两框为新值。

## 关键设计决策

1. 问题①用 `is None / len()` 判空而非 `np.atleast_*`，最小改动且语义清晰；`recognize` 的 `_extract` 本就用 `is not None`，不受影响。
2. 模板识别页的 OCR 识别测试仍针对识别区（普通 ocr 语义），搜索区仅作可视化与持久化管理；改搜索区不触发普通 ocr 重测，避免无谓开销。
3. `search_region` 写回只改配方文件顶层；不自动同步已引用配方的 ocr-search 节点（节点值为初始填充快照，配方改动不强制覆盖节点，与既有设计一致），故不产生节点冲突。

## 未触碰 / 注意

- `assets/interrupts/inventory-full-notice/ocr/go-to-deal-btn.yaml`：用户在制品，未 add。
- 根目录未跟踪诊断文件 `_diag_broadcast.py`、`_diag_smelt.py`、`_scan.py`、`_scan.txt`、`_m_out.txt`、`artifacts/`：非本次创建，去留待用户确认，未 add、未删。
- push / 开 MR 前先用 `check_mrs.py` 核实（Gitee 合并删源分支后同名 push 会重建分支、不进已 merged MR）。
- MR **!8**（feat/fallback-policy-switch → main）仍待用户评审。
- spec008 工作流侧效率项 L1–L5（`docs/performance-tuning.md`）未做；`stash@{0}` 保留。
