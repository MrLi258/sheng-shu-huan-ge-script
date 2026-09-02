# 技术设计与数据约定

沿用 Python/FastAPI/PyYAML/OpenCV、React/TypeScript/React Flow。不添加依赖。plan.md 保留原确认正文，技术实现决策记录在此。

- WorkflowDefinition 增加可选 interface（inputs/locals/outputs）；字段类型使用现有 ValueType 标量子集。return.value.outputs 保存返回表达式。
- TaskDefinition 增加 user_parameters；加载器允许从原始映射解析以便文档预览校验；WorkflowLibrary 在单次运行中缓存任务定义和原始文档快照，并按任务根限制资源路径。
- 执行器使用同步调用栈，在进入函数或弹窗时保存 task/variables/visual producers/event frame，finally 恢复；全局 screen_revision 不回退。
- TaskContext 增加 workflow_library、interrupt_checkpoint、frame 信息和累计弹窗耗时。弹窗检查点返回后必须重新定位动作。
- 完整任务恢复结果与业务结果区分；编排拒绝未确认主页的交接。执行方案只接受 schema_version 2；新增方案 mode=once。
- automation.yaml profile 支持 name；routine 使用 enabled/priority/inputs/complete_when，不接受 order。Task main 标量可声明 static，作为单次方案运行内的共享状态；user_parameters 不能绑定 static。
- Scene 编辑文档采用 scene ID，不接受任意路径；工作流 YAML 与布局文件保存到 Scene 原目录；借用现有编辑器文档形状与预览保存协议。
- 弹窗检测保留后台线程，候选按出现批次逆序、配置优先级排序；执行线程在节点/轮询/动作安全点同步处理，完成后复核消失。
- GET 工作流目录提供接口，POST /runs 增加 inputs；新增 /scenes、/popups 文档与 /automation 配置接口。Popup 列表逐项返回 runnable/reason，调度通过复选框选择可运行定义；所有写入校验版本。

宪章检查：保持禁点/视觉验证/设备抽象/停止优先；纯逻辑用 FakeDevice，不运行真实设备。人工真实游戏验证由用户后续执行并明确标为未执行。
