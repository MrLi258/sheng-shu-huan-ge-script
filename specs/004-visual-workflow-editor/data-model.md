# 数据模型（对应实际字段）

## 节点描述

NodeDescriptor：type、label、category、description、fields、children、scope、example。

FieldDescriptor：name、label、type、required、has_default、default、minimum、maximum、choices、reference、variable_types、description、schema。
schema 使用相对字段路径描述嵌套参数，例如 selection.index；动态 regex-groups 与输入/输出映射使用映射控件。
Loader复用同一注册表检查字段、类型、范围与变量引用。条件表达式额外用受限AST静态校验，不执行表达式。

## 编辑器与布局

TaskDocument：task_id、revision、yaml_text、raw、layout。raw是工作流草稿，task.yaml为唯一持久化业务源。
EditorSnapshot：raw+layout，浏览器保存最近50次撤销状态；不包含设备操作状态。
TaskPreview：task_id、revision、yaml_text、diff；API额外添加结构changes及限时preview_token。

LayoutDocument：nodes按节点ID保存坐标、尺寸、颜色、折叠和note；viewport保存视图；workflow_order只排列标签。
业务节点不会保存在布局文件中。

## 运行与调度

RunSession：id、task_id、mode、status、result、controller、confirmation、thread、context、created_at。
API状态在调试暂停时呈现paused；终态来自统一TaskResult。
DebugController：断点、单步、继续、停止，使用条件变量暂停唯一执行线程。
ConfirmationBroker：一次性确认ID、prompt、可选choices、120秒超时；没有长期execute权限。

RuntimeEvent：sequence、type、timestamp、payload；EventSink保存最新类别快照与调用栈，订阅队列有界。
DeviceLease：owner + 线程锁，锁住整个运行作业；SynchronizedDevice另锁每次设备访问。
DaemonManager：profile、mode、status、state、error、confirmation、interrupts与最近事件。
RuntimeStateStore只在内存保存任务状态，事件最多保留最近2000条；进程重启后重新读取游戏状态。
