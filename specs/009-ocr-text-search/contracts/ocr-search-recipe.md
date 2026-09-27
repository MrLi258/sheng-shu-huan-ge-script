# Contract: OCR 找字素材 / 配方契约

定义「OCR 找字」所引用素材在磁盘上的形态，以及它与现有固定区域 OCR 配方的差异。

## 文件构成

一个可被 ocr-search 引用的 OCR 找字素材 = 当前文档目录下的一个配方：

```text
<task 或 interrupt 根>/
└── ocr/
    └── <recipe-id>.yaml     # 含变量声明、ocr 节点（预处理）、regex 节点（pattern）、capture_sample
```

- 搜索区域**不在配方内**，由引用它的 `ocr-search` 节点的 `search_region` 提供。
- 配方与现有固定区域 OCR 配方同构（schema v2），不引入新文件类型；同一配方可被固定点击或搜索找字复用。

## 与固定区域 OCR 配方的差异

| 方面 | 固定模式（click target.ocr） | 搜索模式（ocr-search） |
| --- | --- | --- |
| ocr.region | **必需**（固定识别区域，点击其中心） | **不使用 / 可省略**（范围由节点 search_region 决定） |
| 候选数量 | 区域识别结果拼接为一段 | 区域内多个文字块，逐块保留 |
| 匹配位置 | 固定区域中心 | 正则命中块的矩形 |
| 正则 | 判定整段是否 matched | 逐块匹配，定位命中块与捕获组 |
| 预处理 / minimum_confidence | 使用 | 使用（相同字段） |

- 实现侧：加载/校验对「搜索模式」的 ocr 节点不强制要求 region；其余字段（preprocess、minimum_confidence）与 regex pattern 照常校验。

## 配方字段约定

- `variables`：至少声明 ocr 的 output / confidence_output / accepted_output 与 regex 的 matched_output；命名捕获组变量按需声明。
- `workflows.main.steps`：
  - ocr 节点：搜索模式下省略 `region`；保留 `preprocess`、`minimum_confidence`。
  - regex 节点：提供 `pattern`（Python 正则，命名捕获组用于 groups 输出）。
- `capture_sample`：记录样例 text / confidence / matched / groups，用于采集回显（不参与运行判定）。

## 示例配方（搜索模式）

```yaml
schema_version: 2
id: red-packet-float
name: red-packet-float OCR 配方
screen:
  width: 720
  height: 1280
variables:
  raw: { type: string, default: '' }
  confidence: { type: float, default: 0.0 }
  accepted: { type: boolean, default: false }
  matched: { type: boolean, default: false }
templates: {}
workflows:
  main:
    steps:
      - id: read
        type: ocr
        # 搜索模式：不配置固定 region
        output: raw
        confidence_output: confidence
        accepted_output: accepted
        minimum_confidence: 0.8
        preprocess:
          grayscale: true
          scale: 2
      - id: extract
        type: regex
        input: raw
        pattern: '(?P<amount>\d+)'
        matched_output: matched
        groups: {}
capture_sample:
  text: '88'
  confidence: 0.99
  matched: true
  groups: { amount: '88' }
```

## 采集侧要求（工作台）

- 采集 OCR 找字素材时：在画面上绘制搜索区域 → 配置预处理与正则 → 测试，返回区域内全部检测块及各自命中情况、命中块矩形与捕获组 → 保存配方。
- 重新打开时：配方字段恢复；搜索区域随引用它的 ocr-search 节点（位于 task.yaml / workflows.yaml）恢复。
