# Data Model: OCR 找字

描述新增节点、OCR 服务多框产物与命中结果的字段、类型与校验规则。仅定义数据契约，不含实现。

## 1. OcrBox（OCR 服务多框检测产物）

一次搜索区域检测返回的单个文字块。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| bounds | `(x1, y1, x2, y2)` 整数 | 文字块轴对齐矩形，**整屏像素坐标**（已完成裁剪偏移与 scale 还原） |
| text | string | 该块识别文字 |
| confidence | float | 该块识别置信度（0..1） |

- 一次检测返回 `list[OcrBox]`；区域内无文字块时返回空列表（非异常）。

## 2. ocr-search 节点（OCR 找字）

| 字段 | 类型 | 必填 | 默认 | 说明 |
| --- | --- | --- | --- | --- |
| search_region | region `{x,y,width,height}` | 否 | null = 全屏 | 搜索区域；检测与识别只在该区域内进行 |
| recipe | ocr-recipe id（string） | 是 | — | 引用当前文档 `ocr/<id>.yaml`，提供预处理、最低置信度与正则 pattern |
| output | 变量名 | 是 | — | 命中结果；变量类型决定单个（match）或全部（match-list） |
| matched_output | 变量名 | 是 | — | 命中状态（boolean） |
| groups | 命名组映射 | 否 | `{}` | `<组名>: { output: 变量名, default?: 字符串 }`，提取正则命名捕获组 |
| selection.order | enum | 否 | `confidence-desc` | `confidence-desc / top-to-bottom / bottom-to-top / left-to-right / right-to-left` |
| selection.index | 整数 ≥0 | 否 | 0 | 多命中时选择的索引（match-list 不截取） |
| retry | 标准 retry 块 | 否 | — | 未命中时按现有重试机制处理（间隔/次数/超时） |

**搜索区域与配方的关系**：配方内 ocr 节点的预处理（grayscale/scale/threshold/invert/color_filter）与 `minimum_confidence`、regex 节点的 `pattern` 被复用；配方内 ocr 的固定识别 region 在搜索模式下**不使用**，搜索范围以节点 `search_region` 为准。

## 3. 输出变量与取值

| 变量 | 声明类型 | 取值 |
| --- | --- | --- |
| output | `match` | 排序后 `selection.index` 对应的命中 `MatchResult`；无命中为 `null` |
| output | `match-list` | 全部命中 `MatchResult` 的元组（按 order 排序）；无命中为空元组 |
| matched_output | `boolean` | 是否存在至少一个命中块 |
| groups.*.output | `string` | 选定命中块的命名捕获组文本；无命中或该组无值时用 `default`，无 `default` 则报错 |

- match 模式下「选定命中块」即 `selection.index` 对应块；match-list 模式下捕获组取排序后第 `selection.index`（默认 0）块。

## 4. MatchResult（扩展来源标记）

在现有 `MatchResult` 上**新增**字段：

| 字段 | 类型 | 默认 | 说明 |
| --- | --- | --- | --- |
| source | string（`template` / `ocr`） | `template` | 结果来源；用于点击前复核分流 |

OCR 命中块的构造约定：

- `source = "ocr"`
- `template_name = recipe id`
- `state = "ocr"`（固定标记，区别于模板的 states/actions 状态名）
- `confidence = OcrBox.confidence`
- `center / bounds = OcrBox` 矩形的中心与边界
- `screen_revision = 当前帧版本`

现有模板匹配产生的 `MatchResult` 不显式设置 source，沿用默认 `template`，行为不变。

## 5. 校验规则（加载期 / 执行期）

- search_region 若提供，必须为非负、宽高为正且不越界（复用现有 region 校验）。
- recipe 必须存在，且其 main 工作流中可取得 ocr 与 regex 节点；正则 pattern 非空且语法合法，否则加载/执行报明确错误。
- output 变量声明类型必须为 `match` 或 `match-list`；matched_output 必须为 `boolean`；groups.*.output 必须为 `string` 变量。
- selection.index 必须为 ≥0 整数。
- groups 中声明的捕获组在正则中不存在时给出明确错误；命中后组无值且未提供 default 时报错（与现有 regex 节点一致）。
- color_filter 启用时自动取无损帧（沿用现有 OCR 逻辑）。

## 6. 复用的既有实体（不新增）

- **OCR 配方（ocr/*.yaml）**：schema v2 文档，含 ocr + regex 的 main 工作流与变量声明。
- **ValueType / VariableDefinition / VariableStore**：复用 `match`、`match-list`、`boolean`、`string`，不新增变量类型。
- **点击 / 禁区 / 动作前门禁 / 授权三级**：命中块作为 match 变量被现有 click 消费。
