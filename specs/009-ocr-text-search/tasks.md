---
description: "Task list for 009 OCR 找字"
---

# Tasks: OCR 找字（搜索区域内按正则定位文字块）

**Input**: `specs/009-ocr-text-search/`（spec.md / plan.md / research.md / data-model.md / contracts/ / quickstart.md）

**Tests**: 本特性为核心识别/执行能力，按 quickstart 纳入后端测试（test_ocr_detect / test_ocr_search_node / test_ocr_match_click）与前端 vitest；测试是合并门槛。

**Organization**: 按用户故事分组，US1 为可独立交付的 MVP。

## Format: `[ID] [P?] [Story?] 描述（路径）`

- **[P]**：可并行（不同文件、无未完成依赖）
- **[Story]**：所属用户故事（US1/US2/US3）

---

## Phase 1: Setup

- [ ] T001 确认当前位于 `feat/ocr-text-search` 分支、无新增依赖（RapidOCR PP-OCRv6 已安装）；运行 `uv run pytest` 记录全绿基线作为回归起点。

---

## Phase 2: Foundational（阻塞所有故事）

**目的**：扩展命中结果的数据模型，US1 构造 OCR 块与 US2 点击复核分流都依赖它。

- [ ] T002 在 `src/shengshu_bot/vision.py` 的 `MatchResult` 增加字段 `source: str = "template"`（取值 `template`/`ocr`），同步其序列化/转换（to-dict 等），保持位置参数与所有现有构造点（vision.py、executor.py、tests）行为不变。

**Checkpoint**：MatchResult 可区分来源，现有模板结果默认 template、行为不变。

---

## Phase 3: User Story 1 - 在搜索区域内按正则定位文字块 (P1) 🎯 MVP

**Goal**：新增 `ocr-search` 节点，在搜索区域内检测多文字块、逐块识别并用正则匹配，返回命中块位置与命名捕获组。

**Independent Test**：搜索区域内含多块、其中一块满足正则 → 命中、返回与该块对齐的矩形并提取捕获组；无块满足 → 可靠判未命中。

### 测试（先写，确认失败）

- [ ] T003 [P] [US1] 新建 `tests/test_ocr_detect.py`：多框解析与坐标换算（scale=2、带区域偏移、贴边界、四点→矩形、置信度过滤、无框返回空）。
- [ ] T004 [P] [US1] 新建 `tests/test_ocr_search_node.py`：节点命中/未命中、排序与索引、match-list、命名捕获组与 default、retry、无文字块、非法正则、省略区域=全屏。

### 实现

- [ ] T005 [US1] 在 `src/shengshu_bot/ocr/service.py` 新增 `OcrBox`（`bounds:(x1,y1,x2,y2)` 整屏像素、`text:str`、`confidence:float`）。
- [ ] T006 [US1] 在 `src/shengshu_bot/ocr/service.py` 新增多框检测方法：裁剪 search_region → 预处理（记录 scale）→ 调用 RapidOCR → 解析 `boxes/txts/scores` → 四点转轴对齐矩形 → `/scale` 还原 → `+region` 偏移换算整屏坐标 → 按 minimum_confidence 过滤 → 返回 `list[OcrBox]`；无文字块返回空列表（非异常）。
- [ ] T007 [P] [US1] 在 `src/shengshu_bot/workflow/descriptors.py` 新增 `ocr-search` 节点描述符与字段（search_region、recipe、output、matched_output、groups、selection.order/index、retry）。
- [ ] T008 [US1] 在 `src/shengshu_bot/workflow/loader.py`（及节点校验处）注册 `ocr-search`：校验 recipe 存在且含 ocr+regex、正则非空且合法、output 为 match/match-list、matched_output 为 boolean、groups 输出为 string、index≥0；搜索模式下不强制配方 ocr.region。
- [ ] T009 [US1] 在 `src/shengshu_bot/workflow/executor.py` 实现 `ocr-search` 执行：调多框检测 → 逐块 `re.search` → 构造 `MatchResult(source="ocr", template_name=recipe id, state="ocr", confidence/center/bounds)` → 按 order 排序 → 依 output 类型返回 match / match-list → 设置 matched_output → 提取 groups（无值按 default、无 default 报错）→ 套用现有 retry。
- [ ] T010 [US1] 运行 `uv run pytest tests/test_ocr_detect.py tests/test_ocr_search_node.py -v` 全绿，再 `uv run pytest` 确认无回归（FR-012）。

**Checkpoint**：US1 可独立定位命中块并提取捕获组，现有任务行为不变。

---

## Phase 4: User Story 2 - 点击命中的文字块 (P2)

**Goal**：OCR 命中块可作为点击目标，点击前做 fresh「OCR+正则」复核，复用门禁/禁区/授权，形成「找到→点对」闭环。

**Independent Test**：命中后接 click，点落在块矩形内；复核未通过或命中禁区时不点击。

### 测试

- [ ] T011 [P] [US2] 新建 `tests/test_ocr_match_click.py`：复核通过才点击（点为块中心）、复核失败不点击、禁点区拦截、负向（未命中）零点击。

### 实现

- [ ] T012 [US2] 在 `src/shengshu_bot/workflow/executor.py` 抽取可复用方法 `_ocr_matches_in_region(frame, recipe, region)`（多框检测 + 逐块正则，返回命中块与匹配对象），供 ocr-search 节点与点击复核共用。
- [ ] T013 [US2] 在 `src/shengshu_bot/workflow/executor.py` 的点击前复核（`_candidate`）按 `source` 分流：`template` 维持现有像素复核；`ocr` 在原框 bounds（加少量 margin）调 `_ocr_matches_in_region` 做 fresh 复核，仍命中则用新框中心、未命中按验证策略失败且不点击。
- [ ] T014 [US2] 确认 OCR 块点击同样经过禁点区（forbidden regions）、动作前门禁（action_gate）与授权三级；如有缺口补齐（默认应已复用 click 主链路）。
- [ ] T015 [US2] 运行 `uv run pytest tests/test_ocr_match_click.py -v` 全绿，再 `uv run pytest` 全量回归。

**Checkpoint**：US1+US2 均独立可用，命中块可安全点击。

---

## Phase 5: User Story 3 - 工作台采集与编辑 OCR 找字素材 (P3)

**Goal**：在工作台绘制搜索区域、配置配方与正则、识别测试看到候选块与命中情况、保存并重开可加载。

**Independent Test**：工作台内完成「绘制搜索区域 → 配置正则 → 识别测试见命中块 → 保存 → 重开加载」，不手写配置。

- [ ] T016 [US3] 探查并记录：工作台 OCR 识别测试/素材接口（`src/shengshu_bot/workbench/server.py`、`assets.py` 及相关 ocr 接口）与前端节点表单/采集组件（`web/src/App.tsx`、`web/src/OcrRegionEditor.tsx`、`web/src/ClickTargetEditor.tsx`、节点描述符定义文件）的数据流与挂载点。
- [ ] T017 [US3] 后端：扩展/新增 OCR 识别测试接口以支持搜索模式——入参搜索区域 + 配方，返回候选框列表（每框 bounds/text/confidence/matched 及命名捕获组）。
- [ ] T018 [P] [US3] 前端：注册 `ocr-search` 并生成节点表单（搜索区域绘制、recipe 选择、output/matched_output/groups、selection、retry），复用现有 region 绘制与变量选择控件。
- [ ] T019 [US3] 前端：识别测试/采集画布叠加展示全部候选框、文字与置信度，并高亮命中块（搜索模式结果可视化）。
- [ ] T020 [US3] 前端：保存（搜索模式配方 ocr 可无 region + ocr-search 节点含搜索区域与输出映射）与重新打开时完整恢复（配置与命中/候选信息回显）。
- [ ] T021 [US3] 在 `web/` 运行 `pnpm test` 通过、`pnpm build` 成功，并提交构建产物 `src/shengshu_bot/workbench/static/`。

**Checkpoint**：用户可不手写配置完成 OCR 找字素材的采集、测试、保存与重载。

---

## Phase 6: Polish & Cross-Cutting

- [ ] T022 [P] 新建 `docs/ocr-text-search.md` 用户手册：概念、字段、固定 vs 搜索模式、采集步骤、性能准则（收紧区域、避免全屏与极宽/极扁条带）。
- [ ] T023 执行 `quickstart.md`：自动化部分（全量 pytest + 前端 build）；真机部分由用户按 quickstart 在稳定界面（底部导航）完成只读定位与点击闭环，并如实记录结果。
- [ ] T024 更新 `docs/handoff/` 交接文档（含真机验证状态，未验证不得声称通过）。
- [ ] T025 推送 `feat/ocr-text-search`；推送前用 check_mrs.py 核实目标 MR 状态，再按用户指示开 MR（Gitee 合并删分支后同名 push 会重建分支，须新开 MR）。

---

## Dependencies & 执行顺序

- **Setup (T001)** → **Foundational (T002)**：T002 阻塞 US1/US2。
- **US1 (T003–T010)**：依赖 T002；是 MVP，阻塞 US2（复核复用多框检测）。
- **US2 (T011–T015)**：依赖 US1（T005/T006）与 T012。
- **US3 (T016–T021)**：节点表单/接口依赖 US1；点击相关可视化依赖 US2；可在接口契约定后并行前端。
- **Polish (T022–T025)**：依赖所选故事全部完成。

### 并行机会

- T003 与 T004（不同测试文件）可并行。
- T007（descriptors）与 T005/T006（service）在字段契约定后可并行。
- T011 与 US2 实现中不冲突的部分可并行。
- T018（前端表单）与 T017（后端接口）在契约定后可并行；T022 文档可与 US3 并行。

---

## Implementation Strategy

### MVP First（仅 US1）

1. T001–T002 打底；
2. 完成 US1（T003–T010）；
3. 停下独立验证：多框定位、坐标准确、捕获组、负向判未命中、全量回归通过。

### Incremental Delivery

US1（定位）→ US2（安全点击闭环）→ US3（工作台采集），每个故事独立可测、不破坏既有能力；最后统一 Polish、真机验收、开 MR。

## Notes

- 仅 add 本任务目标文件，不 `git add .`，不碰在制品与根目录诊断文件（_diag/_scan/artifacts）。
- 代码 / 素材 / 构建产物 / 文档分开提交，使用 feat:/fix:/chore:/docs: 前缀。
- det/rec 分离（检测不放大）为后续可选优化，本期不实现（见 research.md 性能实测）。
