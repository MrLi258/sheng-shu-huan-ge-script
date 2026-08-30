# 实施计划：可视化开发与运行工作台

## 技术上下文

- Python 3.12、uv、FastAPI、Uvicorn、现有 ADB/OpenCV/RapidOCR 运行时。
- React、TypeScript、Vite、`@xyflow/react`；前端构建产物作为 Python 包资源离线提供。
- `task.yaml` 使用 ruamel.yaml 安全编辑，正式语义继续由 `TaskDefinitionLoader` 验证。
- 本地 WebSocket 传输运行、调试、调度和确认事件。
- 目标环境为 Windows、单设备、720×1280；不改变 schema v2。

## 宪章检查

- 视觉确认后行动：调试暂停和网页确认后强制视觉结果失效并重新定位。
- 安全边界：禁区检查保持在运行时，execute 额外要求任务 ID 解锁。
- 设备解耦：Web 层只调用 TaskContext/AndroidDevice 公共接口。
- 分层测试：Python、前端组件、API 和浏览器端到端测试均纳入门禁。
- 失败可诊断：接口返回字段路径、节点 ID、运行事件和失败截图。
- CLI 保留，GUI 不成为运行的唯一入口。

## 架构

```text
CLI workbench
→ WorkbenchServer（本地令牌、静态资源）
  ├─ CatalogService → NodeTypeRegistry / Scenes / Extensions
  ├─ TaskEditorService → YAML importer/compiler/Loader/history
  ├─ CaptureService → DeviceSession / Collector / OCR
  ├─ RecognitionService → VisionEngine / SceneRecognizer
  ├─ RunManager → WorkflowExecutor / DebugController / EventHub
  └─ DaemonManager → Scheduler / RuntimeStateStore

React Workbench
├─ Environment
├─ Assets & Capture
├─ Structured Workflow Editor
├─ Recognition Lab
├─ Run Debugger
├─ Scheduler Dashboard
└─ Logs & Failures
```

## 实施阶段

1. 建立 NodeDescriptor 单一目录及参数覆盖测试。
2. 建立 EditorDocument、YAML 双向转换、摘要、预览、备份和原子保存。
3. 建立受保护 FastAPI、任务/目录/识别/采集接口。
4. 建立运行事件、DebugController、确认代理和设备作业互斥。
5. 建立 React 工作台、结构化子画布与动态属性表单。
6. 整合网页采集、识别、调试、doctor、daemon 和日志。
7. 生成离线静态资源，补齐完整中文文档并执行所有门禁。

## 复杂度说明

前端工具链是本功能的必要开发依赖，但运行时使用随包静态资源，不违反 Python/uv 主运行约束。Web 调试通过事件钩子扩展现有执行器，不复制任务语义。
