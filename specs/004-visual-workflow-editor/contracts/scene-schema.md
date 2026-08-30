# 场景库契约

scene.yaml 包含 schema_version、id、name、parent、anchors、return_workflow。锚点使用模板定义，region 可选。

相邻 workflows.yaml 使用完整 schema v2 TaskDefinition 结构，保存该场景共享的变量、模板和返回工作流。return_workflow 必须引用此文件中的命名工作流，不引用普通任务。

识别返回匹配路径、主叶子、候选叶子和前三名。confirm 可选候选，execute 取最高有效分，dry-run 不执行路线。未知场景零动作。
