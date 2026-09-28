# OCR 找字（ocr-search 节点）

本手册记录 spec 009 落地后的 OCR 区域搜索机制（低频变化）。当目标文字位置不固定、会在一个范围内漂移时，用 `ocr-search` 在大搜索区域内检测多个文字块、逐块识别并用正则匹配，返回命中文字块的整屏矩形，可直接点击。

## 1. 何时使用

- **ocr + regex（旧）**：只识别一个**固定区域**，把区域内所有文字拼成一段再匹配；无法知道具体命中的是哪一块，也拿不到每块坐标。
- **template**：在搜索区域内按**色彩/像素相似度**找图。
- **ocr-search（新）**：在搜索区域内按**文字内容的正则匹配度**找字。类比 template 的“搜索区域 + 匹配区域”，只是把“色彩相似度”换成“OCR 结果的正则匹配”。

适用：列表里多个同类条目、按钮文字固定但条目位置随滚动或状态变化、需要按文字定位并点击其中一个。

## 2. 节点字段

| 字段 | 说明 |
| --- | --- |
| `search_region` | 搜索区域（x/y/width/height）；省略时为整屏。 |
| `recipe` | 必填，引用一个 OCR 配方（其 main 须含 ocr + regex 两个节点）。 |
| `output` | 必填，命中结果输出变量，类型 `match`（单个）或 `match-list`（多个）。 |
| `matched_output` | 必填，布尔变量，是否至少有一个命中。 |
| `groups` | 可选，按配方 regex 的命名组提取文本：`组名: {output: 变量, default?: 值}`。 |
| `selection` | `order`（confidence-desc / confidence-asc / top-to-bottom / left-to-right / closest-to-farthest，默认 confidence-desc）与 `index`（默认 0）。 |
| `retry` | 内置抗波动重试：`max_retries`、`interval_seconds`。 |

## 3. 配方要求

`recipe` 指向的配方与普通 OCR 配方结构相同：main 中一个 `ocr` 节点（提供 `preprocess`、`minimum_confidence`）紧随一个 `regex` 节点（提供 `pattern` 与命名组）。ocr-search 复用该配方的预处理参数与正则，不另起一套。

## 4. 输出与点击

- 不新增变量类型：命中文字块复用 `match` / `match-list`，每个命中是一个 `MatchResult`（`source="ocr"`、`template_name` 为配方 id、`bounds` 为该文字块整屏矩形、`center` 为块中心）。
- 输出 `match` 时按 `selection` 排序后取 `index` 对应一块；输出 `match-list` 时返回全部命中。
- 后续 `click` 用 `target.variable` 指向命中块即可点击其中心。

### 点击前 OCR 复核

点击命中块与点击模板候选走同一套候选校验：

- 若与定位时是**同一帧**，直接点击（坐标来自当前帧，安全）。
- 若已**跨帧**（中间经过其他节点、弹窗或重试），点击前在原文字框四周外扩少量边距的区域内**重新检测文字块并再次正则匹配**，取中心距原中心最近的命中块点击；`relocalize` 策略则在配置半径内重定位。
- 复核不到匹配文字（按钮已消失或变化）时 **fail-closed**，不点击并按节点错误/重试处理。

禁点区、动作门禁（action_gate）与三级授权（dry-run / confirm / execute）对 OCR 命中块同样生效。

## 5. 性能

纯 CPU、ONNX 运行时，采用一体方案（预处理后整区域检测 + 识别，耗时可预测），已预热的墙钟时间约：

| 搜索区域 | 耗时 |
| --- | --- |
| 小（单个按钮尺度） | ~0.35s |
| 中（宽扁条带） | ~0.83s |
| 大（整屏） | ~1.3s |

OCR 不属于动作主路径（点击定位以模板毫秒级为主）；缩小 `search_region` 可近似线性降低耗时。检测器/识别器分离调用列为后续可选优化。

## 6. 工作台采集

1. 在节点面板添加 `ocr-search` 节点（节点选择器中与 OCR 同类）。
2. 若没有配方，先用采集面板的「OCR 区域模式」采集：红框框选 OCR 识别小区域，再点「框选搜索范围（蓝）」勾画该文字可能漂移的大范围；蓝框随配方保存为配方自带搜索区域（不勾画则默认整屏）。
3. 在 OcrSearchEditor 中选择配方：节点会**自动填充**配方自带的搜索区域，无需手输坐标；仍可在「区域来源」改回整屏、手动微调，或点「恢复为配方搜索区域」。
4. 配置候选排序与序号；需要命名组时为每个组绑定输出变量。
5. 点击“在设备当前画面测试搜索”：灰色框为全部检测文字块，绿色框为正则命中块，并显示命中数量与命名组。
6. `output` / `matched_output` 变量在节点属性中绑定；保存工作流后生效。
7. 「模板识别」页也可微调 OCR 素材：勾选「允许编辑框选」后画面同时显示橙色识别区与蓝色搜索区，用「框选编辑类型」切换要调整的区域，拖动后「生成变更预览」；识别区写入配方 OCR 节点，搜索区写入配方顶层。
8. 当配方带搜索区时，「识别」会在**蓝色搜索区内逐块检测、用 regex 命中目标文字块**（命中块标绿、其余块标灰），而不是只识别橙色小框；删除搜索区后才回到固定小框 OCR。这与 ocr-search 节点运行时语义一致。

## 7. 示例

```yaml
- id: find-claim
  type: ocr-search
  search_region: {x: 0, y: 600, width: 720, height: 400}
  recipe: claim-button
  output: claim_button          # match
  matched_output: claim_found   # boolean
  selection: {order: top-to-bottom, index: 0}
  retry: {max_retries: 3, interval_seconds: 1}
- id: tap-claim
  type: click
  target: {variable: claim_button}
```
