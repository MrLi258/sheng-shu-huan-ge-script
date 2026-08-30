# task.yaml schema v2 契约

根字段：schema_version、id、name、screen、forbidden_regions、variables、templates、workflows。main 必填。

节点：set、ocr、regex、match、click、swipe、sleep、assert、wait-until、if、while、break、continue、call-workflow、call、return、fail、noop。

所有变量预声明、节点 ID 全局唯一、while 双上限必填、break/continue 必须在循环内、调用图不得递归。

视觉函数位于 src/shengshu_bot/extensions/tasks/，注册输出名和类型；YAML outputs 将返回名映射到已声明兼容变量。

