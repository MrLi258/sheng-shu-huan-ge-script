# Contract: ocr-search 节点（OCR 找字）

定义节点的输入、读取行为、输出、错误条件与衔接方式。节点本身**只读**（不点击、不滑动），副作用由后续 click 节点承担。

## 输入

| 键 | 必需 | 说明 |
| --- | --- | --- |
| search_region | 否 | 搜索区域 `{x,y,width,height}`，省略为全屏 |
| recipe | 是 | OCR 配方 id（`ocr/<id>.yaml`），提供预处理、最低置信度、正则 pattern |
| output | 是 | 命中结果变量（`match` 或 `match-list`） |
| matched_output | 是 | 命中状态变量（`boolean`） |
| groups | 否 | 命名捕获组映射 |
| selection | 否 | `order`（默认 confidence-desc）、`index`（默认 0） |
| retry | 否 | 未命中重试（标准 retry 语义） |

## 读取 / 处理行为

1. 解析搜索区域（省略为全屏），加载配方，取 ocr 预处理/最低置信度与 regex pattern。
2. 取当前帧（配方 color_filter 启用时取无损帧）。
3. 在搜索区域 crop 上执行一次「检测 + 识别」，得到区域内全部文字块；块坐标按 `/scale + 区域偏移` 换算为整屏坐标。
4. 按 `minimum_confidence` 过滤低置信度块。
5. 逐块 `re.search(pattern, block.text)`，命中块构造为 `MatchResult(source="ocr")`，并保留该块匹配对象（命名捕获组）。
6. 命中块按 selection.order 排序。

## 输出

- output 为 `match`：返回 index 对应命中块，无命中为 `null`。
- output 为 `match-list`：返回全部命中块元组，无命中为空元组。
- matched_output：是否存在命中块。
- groups.*：选定命中块的命名捕获组；无值按 default，无 default 报错。

## 错误条件（须明确、可诊断）

- 未配置 OCR 服务。
- 配方不存在、缺少 ocr/regex 节点、正则为空或语法非法。
- output / matched_output / groups 输出变量类型不符。
- 命中后捕获组无值且未提供 default。
- 重试耗尽仍未命中：按标准 retry 的失败语义返回（match 输出为 null 或抛出超时，依 retry 配置）。

## 衔接

- 后续 `click` 以 `target.variable = output` 消费命中块；点击前按 `source="ocr"` 重新做「OCR + 正则」复核，通过后点击，且经过禁区/门禁/授权。
- 节点不直接产生任何设备动作。

## 示例（YAML 片段）

```yaml
- id: find-float-packet
  type: ocr-search
  search_region:
    x: 0
    y: 600
    width: 720
    height: 400
  recipe: red-packet-float
  output: float_packet_match          # 变量声明: type: match
  matched_output: float_packet_matched  # 变量声明: type: boolean
  groups:
    amount:
      output: float_packet_amount     # 变量声明: type: string
      default: '0'
  selection:
    order: top-to-bottom
    index: 0
  retry:
    interval_seconds: 0.5
    max_attempts: 10
```
