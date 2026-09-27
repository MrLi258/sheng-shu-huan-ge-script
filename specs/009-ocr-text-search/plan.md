# Implementation Plan: OCR 找字（搜索区域内按正则定位文字块）

**Branch**: `feat/ocr-text-search` | **Date**: 2026-09-27 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/009-ocr-text-search/spec.md`

## Summary

新增一个「OCR 找字（ocr-search）」节点，类比现有 template 的 `match` 多目标节点：在一个较大的**搜索区域**内做文字检测得到多个文字块，逐块识别并用正则表达式匹配，返回正则命中的一个（或多个）块的位置（`match` / `match-list`）与命名捕获组；命中块可直接作为点击目标，且点击前按 OCR 方式做视觉复核。底层复用现有 RapidOCR（PP-OCRv6，检测+识别）、Python 正则与现有点击/门禁/禁区机制，不引入新模型或服务。现有固定区域 OCR / regex 节点及其任务保持不变。

## Technical Context

**Language/Version**: Python 3.12（`>=3.12,<3.13`）

**Primary Dependencies**: RapidOCR（已装，PP-OCRv6 det+rec，onnxruntime）、OpenCV、NumPy；前端 React 19 + Vite（由节点 descriptors 驱动表单）

**Storage**: 文件型素材与配方（`assets/tasks|interrupts/<id>/ocr/*.yaml`、`states|actions/*.png`、`assets.metadata.json`），无数据库

**Testing**: 后端 `uv run pytest`（合成图 + FixedOcrService + FakeDevice）；前端 vitest + `pnpm build`；真机按 quickstart 验证

**Target Platform**: Windows + 雷电模拟器/真机，ADB，720×1280 竖屏

**Project Type**: library + cli + 本地 workbench（FastAPI + React）

**Performance Goals**: 单次「OCR 找字」在搜索区域内一次检测+识别完成（不逐子块重复调用 OCR）；命中定位与点击成功率不低于现有固定区域 OCR / 模板点击

**Constraints**: 稳定性不下降；无负向误点击；命中块坐标须与实际文字对齐；不绕过禁区/门禁/授权三级

**Scale/Scope**: 新增 1 个节点类型 + OCR 服务多框能力 + MatchResult 来源标记；工作台测试端点与前端采集/编辑适配；覆盖所有含位置漂移文字的任务/弹窗

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

- **原则 I（视觉确认后行动）**：OCR 找字为只读视觉定位；命中块在点击前以 fresh 截图重新做「OCR + 正则」复核（区别于模板框的像素复核），通过后方可点击。**通过**。
- **原则 II（安全边界不可绕过）**：命中块点击复用现有禁区检查、动作前门禁与 dry-run/confirm/execute 授权三级，不新增危险动作。**通过**。
- **原则 III（设备与业务解耦）**：文字检测/识别经 `OcrService` 接口、动作经设备接口，新节点不直接绑定 ADB 或雷电命令。**通过**。
- **原则 IV（分层测试是合并门槛）**：坐标换算、逐块正则、排序/索引、命中块点击复核等以合成数据 + FakeDevice 自动测试，保持 pytest 全绿；真机按 quickstart 验证。**通过**。
- **原则 V（失败必须可诊断）**：无文字块、正则非法、未命中、捕获组缺省等返回明确状态，不吞异常、不继续副作用。**通过**。

无宪章违例，Complexity Tracking 不填。Phase 1 设计后复核结论不变。

## Project Structure

### Documentation (this feature)

```text
specs/009-ocr-text-search/
├── spec.md
├── plan.md              # 本文件
├── research.md          # Phase 0：关键技术决策（多框解析/坐标换算/命中块复核）
├── data-model.md        # Phase 1：节点字段与数据结构
├── quickstart.md        # Phase 1：真机/合成验证步骤
├── contracts/           # Phase 1：节点契约与 OCR 找字素材契约
│   ├── node-contract.md
│   └── ocr-search-recipe.md
└── tasks.md             # Phase 2（$speckit-tasks 生成，非本命令产物）
```

### Source Code (repository root)

```text
src/shengshu_bot/
├── ocr/
│   └── service.py                 # 新增 OcrBox 结构与 detect() 多框检测（含坐标换算）
├── vision.py                      # MatchResult 增加来源标记 source（template/ocr）
├── workflow/
│   ├── descriptors.py             # 新增 ocr-search 节点描述与字段 schema
│   ├── loader.py                  # ocr-search 节点字段校验、输出变量类型校验
│   ├── executor.py                # ocr-search 执行；抽取可复用的“区域内 OCR+正则”方法；
│   │                              #   _candidate 按 source 分流（ocr 框走 OCR 复核）
│   └── values.py                  # 复用 ValueType.MATCH / MATCH_LIST（无需新增类型）
└── workbench/
    └── server.py                  # ocr_test 端点支持搜索区域模式（返回候选框+命中框）

web/src/                            # 节点面板/属性表单（descriptors 驱动）、采集测试候选框可视化
└── （相关组件；改后 pnpm build，产物入 src/shengshu_bot/workbench/static）

tests/
├── test_ocr_detect.py             # 多框解析与坐标 /scale+偏移 换算
├── test_ocr_search_node.py        # 节点：命中/未命中/排序/索引/match-list/过滤/捕获组/retry
└── test_ocr_match_click.py        # 命中块点击：OCR 复核、禁区、负向不点击
```

**Structure Decision**: 采用既有单库布局（src/shengshu_bot）。新能力以「一个新节点 + OCR 服务多框方法 + MatchResult 来源标记」三处最小改动落地；命中框复用 `match` / `match-list` 变量类型与现有点击链路，不新增变量类型、不复制节点。前端复用 descriptors 驱动的属性表单与现有 region 绘制，仅扩展候选框可视化。

## Complexity Tracking

> 无宪章违例，无需填写。
