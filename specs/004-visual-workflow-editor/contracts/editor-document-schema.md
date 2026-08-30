# 编辑器文档契约

GET /tasks/{id} 返回：

```json
{
  "task_id": "daily-activity-exp",
  "revision": "sha256:...",
  "yaml_text": "完整原始 YAML",
  "raw": {"schema_version":2,"id":"daily-activity-exp","name":"经验副本","workflows":{"main":{"steps":[]}}},
  "layout": {"nodes":{},"viewport":{"x":0,"y":0,"zoom":1},"workflow_order":["main"]}
}
```

raw 是业务草稿，不保存到第二份业务JSON。YAML文件始终是真源；每次打开重新解析。变量float默认值从JSON数值恢复为YAML浮点数，避免0.0退化为integer。

布局只允许 nodes、viewport、workflow_order 和服务维护的 schema_version/task_id/source_revision。节点布局允许 x/y/position/width/height/color/collapsed/note，不能写入工作流节点参数。
删除节点后加载时清理失效布局；新节点使用默认位置。按节点ID保留原YAML注释。

保存先POST preview，携带 source_revision、yaml_text、layout。响应返回规范化 yaml_text、文本diff、结构changes和一次性preview_token。
PUT必须提交响应中的规范化文本、同一layout、source_revision、preview_token和confirmed:true。
令牌10分钟过期且使用一次。预览后修改任一内容必须重新预览。

摘要冲突、Loader失败或未确认时不覆盖正式文件；替换前备份两个文件到.history，第二次替换失败时回滚。
