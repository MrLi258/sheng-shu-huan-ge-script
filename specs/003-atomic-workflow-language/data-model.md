# 数据模型

## VariableDefinition

- name：合法标识符且任务内唯一
- type：string、integer、float、boolean、point、rectangle、match、match-list
- default：与类型一致；内部视觉类型允许 null

## TemplateDefinition

- id、file、threshold
- region：可选像素区域
- offset：点击偏移

## WorkflowDefinition

- name：任务内唯一，main 必填
- steps：递归节点列表
- 最大结构与调用深度 16

## WorkflowValue

- 普通标量或带 screen_revision 的视觉值
- 设备动作后屏幕版本增加，旧视觉值不可点击

## RegexGroup

- group、output、default
- 输出变量必须为 string；matched_output 必须为 boolean

## SceneDefinition

- id、name、parent、anchors、return_workflow
- 父关系无环；场景目录最大深度 16

## WorkflowReturn

- status：completed、waiting、skipped、success、failed
- retry_after_seconds：waiting 时为正数
- message：可选诊断文本

