# 实施任务：可视化开发与运行工作台

## Phase 1：设置

- [X] T001 增加 workbench Python 与前端依赖并配置包内静态资源 `pyproject.toml`、`web/package.json`
- [X] T002 建立 FastAPI/React 工作台目录和测试入口 `src/shengshu_bot/workbench/`、`web/`
- [X] T003 将 Spec 03 全部文档同步为 Spec 04 完整快照 `specs/004-visual-workflow-editor/`

## Phase 2：公共基础

- [X] T004 [P] 为全部节点参数编写描述覆盖测试 `tests/test_node_descriptors.py`
- [X] T005 实现 NodeTypeRegistry 并让 Loader 复用公共约束 `src/shengshu_bot/workflow/descriptors.py`
- [X] T006 [P] 编写 YAML/EditorDocument 往返、摘要和冲突测试 `tests/test_workbench.py、tests/test_workbench_safety.py`
- [X] T007 实现编辑器模型、导入、编译、预览、历史备份和原子保存 `src/shengshu_bot/workbench/documents.py`
- [X] T008 实现本地令牌、Origin、路径边界和设备作业租约 `src/shengshu_bot/workbench/security.py`

## Phase 3：用户故事 1——可视化搭建工作流

- [X] T009 [P] [US1] 编写任务、节点目录、校验、预览和保存 API 测试 `tests/test_workbench.py、tests/test_workbench_completion.py`
- [X] T010 [US1] 实现任务和目录 API `src/shengshu_bot/workbench/server.py`
- [X] T011 [P] [US1] 实现前端任务选择、结构化画布和子画布导航 `web/src/`
- [X] T012 [US1] 实现动态属性表单、所有参数、默认值及错误提示 `web/src/`
- [X] T013 [US1] 实现变量/模板/场景/工作流/函数目录和引用校验 `web/src/`
- [X] T014 [US1] 实现撤销重做、YAML 预览、差异确认和冲突处理 `web/src/`
- [X] T014A [P] [US1] 编写画布、属性表单、默认值、撤销和保存冲突前端测试 `web/src/**/*.test.tsx`

## Phase 4：用户故事 2——素材采集与识别

- [X] T015 [P] [US2] 编写网页采集、OCR、识别覆盖测试 `tests/test_workbench_capture.py`
- [X] T016 [US2] 抽取无 GUI 采集服务并实现四种采集 API `src/shengshu_bot/workbench/server.py、src/shengshu_bot/collector.py`
- [X] T017 [US2] 实现网页框选、region、阈值、偏移及 OCR 正则实验室 `web/src/`
- [X] T018 [US2] 实现模板和场景识别叠加结果 API 与页面 `src/shengshu_bot/workbench/server.py`、`web/src/`
- [X] T019 [US2] 将 capture-ui CLI 定向至工作台对应页面并保留本地图片参数 `src/shengshu_bot/cli.py`

## Phase 5：用户故事 3——运行与断点调试

- [X] T020 [P] [US3] 编写事件、断点、单步、确认、坐标失效和 execute 解锁测试 `tests/test_workbench_safety.py、web/e2e/workbench.spec.ts`
- [X] T021 [US3] 实现 RuntimeEventSink 与 DebugController `src/shengshu_bot/workbench/debug.py`
- [X] T022 [US3] 在 WorkflowExecutor 节点边界发布事件并支持安全暂停 `src/shengshu_bot/workflow/executor.py`
- [X] T023 [US3] 实现 RunManager、网页确认代理和 WebSocket 事件中心 `src/shengshu_bot/workbench/runs.py`
- [X] T024 [US3] 实现调试画布高亮、断点、单步、变量、截图和调用栈页面 `web/src/`
- [X] T025 [US3] 实现 execute 任务 ID 二次解锁和断连取消 `src/shengshu_bot/workbench/runs.py`、`web/src/`

## Phase 6：用户故事 4——环境与调度

- [X] T026 [P] [US4] 编写 doctor、租约和 daemon 生命周期测试 `tests/test_workbench.py、web/e2e/workbench.spec.ts`
- [X] T027 [US4] 抽取环境诊断服务并实现设备页面 `src/shengshu_bot/workbench/server.py`、`web/src/`
- [X] T028 [US4] 实现 DaemonManager、状态 API 和安全暂停/停止 `src/shengshu_bot/workbench/daemon.py`
- [X] T029 [US4] 实现调度仪表盘、事件、等待和弹窗状态页面 `web/src/`
- [X] T030 [US4] 实现日志和失败截图安全浏览 `src/shengshu_bot/workbench/server.py`、`web/src/`
- [X] T030A [P] [US4] 编写完整工作台浏览器端到端测试 `web/e2e/workbench.spec.ts`

## Phase 7：用户故事 5——完整文档与交付

- [X] T031 [P] [US5] 更新完整 YAML HTML 手册并覆盖全部参数 `specs/004-visual-workflow-editor/yaml-configuration-guide.html`
- [X] T032 [P] [US5] 编写工作流编辑器 HTML 手册 `specs/004-visual-workflow-editor/workflow-editor-guide.html`
- [X] T033 [P] [US5] 编写完整工作台 HTML 手册 `specs/004-visual-workflow-editor/workbench-user-guide.html`
- [X] T034 [US5] 更新 README 和 quickstart `README.md`、`specs/004-visual-workflow-editor/quickstart.md`
- [X] T035 构建并打包离线前端资源 `src/shengshu_bot/workbench/static/`
- [X] T035A 编写并运行 400 行任务加载性能验收 `tests/test_workbench_performance.py`
- [X] T036 执行 pytest、前端测试、浏览器端到端测试、构建、CLI help、文档覆盖和 `git diff --check`

## 依赖与交付策略

- Phase 2 阻塞所有用户故事。
- US1 是最小可用版本；US2 依赖任务保存，US3 依赖画布，US4 可在基础设施后并行，US5 最后冻结。
- 同一文件上的任务顺序执行；标记 `[P]` 的测试或文档可并行准备。
- 所有行为修复先增加失败测试，再实现代码。

## Phase 8: Convergence

- [X] T037 补全嵌套字段描述、有效默认值、示例、动态表单和参数覆盖测试 per FR-004/FR-005/SC-002
- [X] T038 完成结构化拖放、复制、多选、跨容器移动、布局撤销、备注折叠和表达式错误定位 per FR-002/FR-003/US1
- [X] T039 完成变量引用管理、未登记素材登记、OCR预处理预览及识别实验参数应用 per FR-006/FR-007/FR-010
- [X] T040 完成任务预览令牌绑定、结构差异、保存并发和统一错误响应测试 per FR-008/FR-009/SC-004
- [X] T041 完成调试画布、调用栈、循环等待进度、确认详情及授权会话验证 per FR-011/FR-012
- [X] T042 完成设备配置预览、daemon模式与中断状态、日志截图浏览及生命周期测试 per FR-013/FR-014/FR-015
- [X] T043 完成完整业务浏览器端到端、400行画布两秒性能、详细中文手册及覆盖检查 per FR-016/SC-001/SC-005/SC-006
- [ ] T044 按 doctor→采集→识别→dry-run→confirm→execute→daemon 完成真实设备逐项验收并记录证据 per Constitution IV（真实设备待人工验收）


## 验收口径

[X] 表示对应软件实现与自动化验收已完成，不代表真实游戏动作已授权。测试按现有职责集中在上述文件，不为计划里的概念服务单独复制模块。T044 保持未完成，待用户指定安全按钮后按 dry-run → confirm → execute 顺序验证；不得用仿真点击冒充真实验收。详细结果见 resumption-audit.md。

