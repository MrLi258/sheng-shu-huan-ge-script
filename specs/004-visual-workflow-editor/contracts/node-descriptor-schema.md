# NodeDescriptor 契约

```json
{
  "type": "wait-until",
  "label": "等待条件",
  "category": "视觉与控制",
  "description": "周期性重新观察，直到条件成立",
  "fields": [
    {"name":"condition","type":"expression","required":true,"description":"布尔表达式"},
    {"name":"timeout_seconds","type":"float","required":false,"default":10,"minimum":0.01},
    {"name":"poll_interval_seconds","type":"float","required":false,"default":0.5,"minimum":0.01}
  ],
  "children": [],
  "example": {"id":"wait-page","type":"wait-until","condition":"matches(\"page\")","timeout_seconds":10}
}
```

每个 Executor 可读取字段必须恰好出现在相应描述中。`required=false` 的字段必须声明有效默认值或明确表示无默认值。UI 不得自行发明字段默认值。
