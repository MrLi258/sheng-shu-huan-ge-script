# 交接：ocr-search 搜索区域采集勾画 + 选配方自动填充

- 日期：2026-09-28
- 分支：`feat/ocr-text-search`（spec009 后续体验增强）
- 状态：代码已本地提交，**未 push、未开 MR**；真机采集勾画待用户验收。

## 目标

修复体验问题：`ocr-search` 节点的搜索区域此前只有「整张屏幕 / 固定区域」，固定区域需手动键入 x/y/width/height，繁琐易错。要求类比 template：在 OCR 素材采集阶段就勾画好搜索区域，节点选配方时自动填充。

## 改动文件

后端：
- `src/shengshu_bot/collector.py`
  - `OcrRegionCapture` 新增可选字段 `search_region: Rect | None = None`。
  - `_ocr_documents`：当 `search_region` 非空，把 `[x1,y1,x2,y2]` 转 `{x,y,width,height}` 写入**配方顶层** `search_region`（不写进 ocr 节点、不写进 task.yaml）。
- `src/shengshu_bot/workbench/server.py`
  - ocr-region 采集构造 cap 时读取 `data["search_region"]`。
  - 配方列表 `ocr_recipes` 每项回传 `search_region`。

前端：
- `web/src/CapturePanel.tsx`：OCR 区域模式放开搜索区域勾画——「框选 OCR 区域（红）」识别小区域、「框选搜索范围（蓝）」大区域；坐标表单、坐标摘要、`makePreview` 的 capture（带 `search_region`）同步打通；切换模式清空搜索框。
- `web/src/OcrSearchEditor.tsx`：选择/切换配方时，若配方带 `search_region` 则自动填充节点搜索区域；新增「已从配方自动填充」提示与「恢复为配方搜索区域」按钮；仍可改整屏或手动微调。
- `src/shengshu_bot/workbench/static/`：已重新 build 提交。

文档：
- `docs/ocr-text-search.md`：第 6 节更新采集勾画与自动填充用法。

## 提交（本地）

- `00a6654` feat: OCR 配方支持采集时勾画搜索区域并随配方持久化（后端 + 前端源码）
- `5f7e51e` chore: 重建工作台静态产物
- `dfc46b2` docs: 手册补充用法

## 验证

- 前端 `pnpm build`（tsc + vite）通过；`pnpm test --run`：**102 passed**。
- 后端 `uv run pytest -q`：**全绿**（仅 starlette/httpx 弃用与 .pytest_cache 权限警告，与改动无关）。
- 端到端回读脚本（agent workspace，不提交）`verify_search_region.py`：带搜索区域配方正确写入 `{x:50,y:100,width:650,height:700}`，不带区域配方不含该字段，且 loader `load_file` 接受新字段。**通过。**
- **真机验收（待用户执行）**：在采集面板 OCR 模式实际勾画蓝框并保存配方，再添加 ocr-search 节点选该配方，确认搜索区域自动填充、可改可恢复。

## 关键设计决策

1. 搜索区域**随 OCR 配方持久化**（配方顶层可选字段 `search_region`），因为「采集配方」与「添加 ocr-search 节点引用配方」是分离的两个时刻，前端会话无法传递，必须落盘。
2. 选配方仅作**初始自动填充、不锁定**：用户可改整屏、手动微调或一键恢复，不牺牲灵活性。
3. 语义分离：普通 ocr 节点的小 `region`（识别区）与 ocr-search 的大 `search_region`（搜索区）互不影响；ocr-search 执行时不使用配方 ocr 节点的 region。

## 未触碰 / 注意

- `assets/interrupts/inventory-full-notice/ocr/go-to-deal-btn.yaml`：用户在制品，未 add。
- 根目录未跟踪诊断文件 `_diag_broadcast.py`、`_diag_smelt.py`、`_scan.py`、`_scan.txt`、`_m_out.txt`、`artifacts/`：非本次创建，去留待用户确认，未 add、未删。
- 后续 push / 开 MR 前先用 `check_mrs.py` 核实（Gitee 合并删源分支后同名 push 会重建分支、不进已 merged MR）。
- MR **!8**（feat/fallback-policy-switch → main）仍待用户评审。
