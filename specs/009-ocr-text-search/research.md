# Research: OCR 找字关键技术决策

所有结论均经代码核实与真机/实跑验证（2026-09-27，RapidOCR PP-OCRv6）。

## D1. OCR 引擎可直接提供「搜索区域内多个文字框」

- **Decision**：复用现有 RapidOCR，新增多框检测方法，直接取其检测+识别一次调用产出的全部文字框。
- **实证**：对 720×1280 全屏调用 `RapidOCR()(img)` 返回 `rapidocr.utils.output.RapidOCROutput`，公开属性含 `boxes / txts / scores / word_results / vis / to_json`。本次返回 **56 个框**：`boxes[i]` 为 `(4,2) float32` 四点坐标，`txts[i]` 为文本，`scores[i]` 为置信度；检测模型 `PP-OCRv6_det_small`、识别 `PP-OCRv6_rec_small`。
- **Rationale**：文字检测（det）本就一次返回区域内全部文本行，天然等价于 template 的「搜索区域内多候选」；无需新增模型或多次调用。
- **Alternatives considered**：
  - 用固定小区域滑窗、逐窗调用现有 recognize 拼接：调用次数多、延迟高、相邻文字易被切分，否决。
  - 引入独立文字检测模型：与 RapidOCR 内置检测重复，增加体积与维护，否决。

## D2. 命中块坐标换算（裁剪 + 放大后回到整屏）

- **Decision**：检测在「搜索区域 crop + 预处理」图上进行；对每个命中四点框先求轴对齐矩形，按预处理缩放比缩回 crop 原尺寸，再加搜索区域原点得到整屏坐标。
  - `rect = (min(x), min(y), max(x), max(y))`（四点 → 矩形）
  - `rect_crop = rect / scale`（坐标与宽高同除；仅 `preprocess.scale` 改变尺寸，默认 2）
  - `rect_screen.x/y = rect_crop.x/y + region.x/y`
- **Rationale**：grayscale / threshold / color_filter 不改变图像尺寸，只有 resize(scale) 改变；框坐标对缩放是线性映射，`/scale` 精确可逆，再加裁剪偏移即回到整屏。
- **Alternatives considered**：
  - 检测用未放大原图、识别再放大（det/rec 分离调用）：坐标最直观，但 RapidOCR 默认 det+rec 一体，分离需调用底层 API、两套预处理，复杂度高；线性换算已足够精确，故不采用。
  - 直接在全屏上检测再按搜索区域过滤：会对全屏做检测，浪费且可能纳入区域外文字，否决。
- **验证要求**：以「合成引擎返回放大坐标系固定框」的单测断言换算结果与预期整屏矩形一致（含 scale=2、带偏移、边界）。

## D3. 逐块正则，而非在拼接全文上匹配

- **Decision**：对每个检测块的文本独立 `re.search(pattern, text)`，命中即把「该块矩形 + 该块的匹配对象（命名捕获组）」记录为一个命中结果。
- **Rationale**：拼接全文会丢失「哪块文字命中」的位置信息，且跨块拼接可能产生跨越边界的误匹配。逐块匹配保证命中位置精确、捕获组归属明确。
- **Alternatives considered**：沿用现有 `_extract` 的空格拼接 + 单次正则：无法定位块，正是本需求要解决的问题，否决。

## D4. 命中块复用 MatchResult，并带来源标记以支持点击前复核

- **Decision**：
  - 给 `MatchResult` 增加字段 `source: str = "template"`（取值 `template` / `ocr`）；OCR 命中块 `source="ocr"`，`template_name` 存 OCR 配方 id，`state` 存固定标记（如 `ocr`），`confidence` 为该块识别置信度，`center/bounds` 为该块矩形。
  - 点击命中块走现有 `target.variable`（match）链路；`_candidate` 按 `source` 分流：
    - `source=template`：维持现有模板像素复核 / 重定位。
    - `source=ocr`：在原框 bounds（可加少量 margin）内重新做「OCR + 正则」，仍命中则用新框（fresh 复核通过），否则按验证策略失败处理（不点击）。
  - 抽取可复用方法 `_ocr_matches_in_region(screen, recipe, region)`，供 ocr-search 节点与 `_candidate` 的 ocr 分支共用。
- **Rationale**：现状 `_candidate` 的 recheck 用 `self.task.templates[template_name].threshold`，OCR 块的 template_name 是配方 id、不在 `task.templates`，直接复用会 KeyError；且宪章 I 要求点击前 fresh 视觉复核，OCR 目标的正确复核方式是「重新 OCR + 正则」而非像素模板匹配。
- **Alternatives considered**：
  - 点击 OCR 块用 `candidate_validation=none`（不复检）：违背「点击前视觉确认」，且坐标可能过期，否决。
  - 新建独立的 OCR 点击节点：与现有 click 能力重复、割裂，否决。

## D5. 节点形态：新增单一节点（方案 A），不改造现有两节点

- **Decision**：新增 `ocr-search` 节点，内部完成「搜索区域检测多框 → 逐块识别 → 正则匹配」，对外输出命中块与捕获组；OCR 预处理/最低置信度与正则 pattern 通过引用现有 OCR 配方（`ocr/*.yaml`）复用。
- **Rationale**：与 template 的 `match` 节点概念对称、心智一致；不触碰现有 ocr/regex 节点逻辑，零回归；命中块直接是 match 变量可点击。
- **Alternatives considered**：方案 B（给 ocr 加搜索区域、regex 改逐块匹配并回传命中框）改动分散、两节点协同状态与向后兼容复杂，否决。

## D6. 与业界实现对照

- **MaaFramework `OCRer`**：在一个/多个 ROI 内执行 DBDetector + Recognizer，产出多结果并支持按 area/random 等排序，再按期望文本匹配、返回命中框用于点击；task schema 中 OCR 提供期望文本（`text`）、替换规则等，`roi` 限定识别边界、`box/target` 为命中位置。与本方案「ROI 内检测多框 → 正则匹配 → 返回命中框」一致。
- **PaddleOCR**：检测返回 `dt_polys`（多框坐标），识别返回文本/分数，并提供置信度过滤与阅读顺序，佐证 D1/D3。
- 来源：
  - https://github.com/MaaXYZ/MaaFramework/blob/main/source/MaaFramework/Vision/OCRer.cpp
  - https://docs.maa.plus/en-us/protocol/task-schema.html
  - https://www.paddleocr.ai/main/en/version2.x/ppocr/quick_start.html

---

## 性能实测备注（纯 CPU / onnxruntime，墙钟 perf_counter，已预热）

对同一画面三种区域：

| 方案 | 小（单按钮 6.5k px） | 中（宽扁条带 85k px） | 大（全屏 921k px） |
| --- | --- | --- | --- |
| 一体：灰度+scale2 后整体识别 | ~0.35s | ~0.83s | ~1.3s |
| 分离：det 原图、rec 才放大 | ~0.30s | ~1.6s | ~0.65s |

观察：
- 一体方案耗时随区域像素数 / 文字块数近似单调，结果可预测。
- 分离方案全屏快约 40%，但对**极宽/极扁条带**，检测器内部 resize 会把长边放大到近万像素（实测 resized 宽约 9824），det 反而更慢；收益强依赖区域宽高比，波动大。

决策：
- **实现先用可预测的一体方案**（D2 的 `/scale + 偏移` 坐标换算）。
- det/rec 分离（检测不放大）列为**后续可选优化**：待真机确认 OCR 找字确成瓶颈，并能按真实区域宽高比调整 det 的 `max_side_len / width_height_ratio` 后再做。
- 使用准则：搜索区域收紧到目标可能出现的最小范围，**避免全屏与极宽/极扁条带**，区域内无关文字尽量少；位置固定的目标继续用固定 OCR/模板。
- OCR 非动作主路径（动作以模板毫秒级为主），OCR 节点仅在少数文字判断处使用；且搜索通常替代「固定区识别不到 → 数秒重试/超时」的更差情形，净延迟多为正收益。
