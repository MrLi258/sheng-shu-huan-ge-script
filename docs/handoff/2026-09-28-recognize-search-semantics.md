# 交接：模板识别页带搜索区的 OCR 改走搜索区逐块 regex 命中

- 日期：2026-09-28
- 分支：`feat/ocr-text-search`（spec009 后续体验修复）
- 状态：代码已本地提交，**未 push、未开 MR**；真机识别待用户验收。

## 问题（用户反馈）

上一轮已让「模板识别」页在勾选「允许编辑框选」后能显示并编辑橙色识别区与蓝色搜索区，但**识别功能仍只在橙色小识别区做普通 OCR**，而不是在蓝色搜索区内寻找能匹配 regex 的文字块。
实例：regex 为 `(熔\s*炼)`，蓝框内有「熔炼」，但橙框偏在「碎片」位置，识别结果 text 为空、matched=false。

## 根因

`/api/v1/recognize` 的 ocr-recipe 分支（server.py 原行1211-1225）始终用 `body.region`（OCR 节点小识别区）调 `ocr_service.recognize(...)` 做固定区 OCR，再对那段文字 regex；**完全没有读取配方顶层 `search_region`，也没有 detect_boxes 逐块匹配**。

## 修复（治本、向后兼容）

后端 `src/shengshu_bot/workbench/server.py`：
- ocr-recipe 分支先解析 `search_data = body.get('search_region', recipe.get('search_region'))`。
- **有搜索区 → 搜索模式（ocr-search 语义）**：在搜索区内 `detect_boxes` 逐块检测，逐块 `re.search(pattern, text)` 取首个命中；返回命中块 text/confidence/groups，`matched`=是否命中；结果图绘制蓝搜索框、灰检测块、绿命中块。
- **无搜索区（search_region=None）→ 固定区模式**：保持原小识别区普通 OCR + regex（橙色框）。
- 统一 preprocess/screen/minimum/pattern 解析，返回结构不变（`ocr`/`screen`/`region`/`crop`/`processed`/`capture`），搜索模式 `processed` 为 None。

前端 `web/src/Modules.tsx`（Recognize）：
- 识别请求 geometry 增加 `search_region: current?.searchRegion`。
- OCR 自动识别 effect 依赖增加 `settings?.searchRegion`，调整搜索区后也会重测。

测试：
- `tests/test_asset_management.py` 新增 `test_recognize_ocr_recipe_search_region_semantics`：monkeypatch `RapidOcrService`（detect_boxes 返回「碎片/熔炼」、recognize 返回「碎片」），断言搜索模式命中「熔炼」、关闭搜索区后小框不匹配。确定性、不依赖字体/真机。

文档：
- `docs/ocr-text-search.md` 第 6 节新增第 8 点，说明带搜索区时识别在搜索区内逐块命中。

## 验证

- 真实 OCR 对照脚本（agent workspace，不提交）`probe_recognize_search.py`：PIL 绘制，小框内「碎片」、搜索区内小框外「熔炼」——
  - 搜索模式：text=熔炼、confidence=0.9988、matched=true；
  - 固定模式：text=碎片、matched=false。**VERIFY OK。**
- 后端 `uv run pytest -q`：**全绿（632）**，仅 starlette/httpx 弃用与 .pytest_cache 权限警告。
- 前端 `pnpm build`（tsc + vite）通过，新产物 index-Bgde6Rof.js；`pnpm test` 此前 102 全过。

## 关键设计决策

1. **「配方是否带搜索区」决定识别模式**：带则搜索区逐块找字（与 ocr-search 节点运行时一致），不带则固定区 OCR，语义清晰且向后兼容。
2. 搜索模式取首个 regex 命中块（与 ocr-search 默认 selection index=0 一致）；多候选排序策略不在模板识别页展开。
3. 搜索模式只改识别路径，不改变持久化字段（仍写配方顶层 `search_region`）；不自动覆盖已引用配方的节点。

## 真机验收（待用户执行）

- 模板识别页选带搜索区的 OCR 配方（如 smelt-subentry-mult），不勾选编辑、直接「识别」：即使橙框没框准，只要蓝框内有「熔炼」，结果应 matched=true、文字=熔炼，结果图中命中块标绿。

## 未触碰 / 注意

- `assets/interrupts/inventory-full-notice/ocr/go-to-deal-btn.yaml`：用户在制品，未 add。
- 根目录未跟踪诊断文件 `_diag_broadcast.py`、`_diag_smelt.py`、`_scan.py`、`_scan.txt`、`_m_out.txt`、`artifacts/`：去留待用户确认，未 add、未删。
- push / 开 MR 前先用 `check_mrs.py` 核实；MR **!8** 仍待评审。
- spec008 工作流侧效率项 L1–L5 未做；`stash@{0}` 保留。
