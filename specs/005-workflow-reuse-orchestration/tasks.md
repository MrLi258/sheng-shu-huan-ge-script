# 实施任务

输入：spec.md、plan.md、data-model.md。保持 plan.md 已确认正文不变。

## Phase 1: Setup
- [X] T001 保存需求编号及技术约定于 specs/005-workflow-reuse-orchestration/spec.md 和 data-model.md；检查宪章与忽略文件。

## Phase 2: Foundational
- [X] T002 为调用签名及用户参数扩展 src/shengshu_bot/workflow/models.py、loader.py、descriptors.py（FR-001/006）。

## Phase 3: US1 函数调用
目标：三个任务共享实现，变量隔离；独立验收为跨任务调用测试。
- [X] T003 [US1] 在 tests/test_workflow_reuse.py 增加函数参数/返回/兼容/依赖错误回归（FR-001/002）。
- [X] T004 [US1] 在 src/shengshu_bot/workflow/library.py 实现受限目录解析、运行依赖快照、调用环和接口检查（FR-002）。
- [X] T005 [US1] 在 src/shengshu_bot/workflow/executor.py 实现独立调用帧、返回输出和事件归属（FR-001/003）。
- [X] T006 [US1] 在 src/shengshu_bot/workbench/documents.py、server.py 增加目录与引用保护（FR-002/003）。
- [X] T007 [US1] 在 web/src/App.tsx、FieldInput.tsx 增加签名及跨任务调用配置，保留共享画布（FR-003）。

## Phase 4: US2 Scene 与主页交接
目标：场景返回流程可编辑且正确交接；独立验收为场景 API 与恢复测试。
- [X] T008 [US2] 在 tests/test_scene_workbench.py 增加路径/版本/恢复失败回归（FR-004/005）。
- [X] T009 [US2] 在 src/shengshu_bot/workbench/scene_documents.py、server.py 实现场景流程读写预览及校验（FR-004）。
- [X] T010 [US2] 在 web/src/App.tsx、CapturePanel.tsx 增加 Scene 进入共享编辑器及调试入口（FR-004）。
- [X] T011 [US2] 在 src/shengshu_bot/scenes/recovery.py、orchestration/task_runner.py 实现父场景校验及主页交接结果（FR-005）。

## Phase 5: US3 任务编排
目标：用户可选参数和任务顺序；独立验收为顺序与参数注入测试。
- [X] T012 [US3] 在 tests/test_workflow_reuse.py、tests/test_orchestration.py 增加参数/顺序/轮次/主页失败回归（FR-006/007）。
- [X] T013 [US3] 在 src/shengshu_bot/orchestration/config.py、scheduler.py、workbench/daemon.py、runs.py 增加公开参数、once/continuous、顺序与边界定时（FR-006/007）。
- [X] T014 [US3] 在 src/shengshu_bot/workbench/server.py 增加执行方案版本预览保存与启动预检（FR-007/012）。
- [X] T015 [US3] 在 web/src/Modules.tsx、ParameterForm.tsx 增加共享参数表单及勾选排序配置（FR-006/007）。

## Phase 6: US4 嵌套弹窗
目标：A/B/C 处理后准确返回；独立验收为动作序列、过期坐标与超时测试。
- [X] T016 [US4] 在 tests/test_nested_popups.py 增加嵌套、重复/过期候选、停止/超时/视觉失效测试（FR-008/009/010）。
- [X] T017 [US4] 在 src/shengshu_bot/orchestration/popup_monitor.py、popup_handler.py、interrupts.py 实现稳定证据、出现周期与有界嵌套（FR-008/009）。
- [X] T018 [US4] 在 src/shengshu_bot/runtime.py、workflow/executor.py、workbench/runs.py、daemon.py 接入安全检查点与可恢复执行（FR-009/010）。
- [X] T019 [US4] 在 src/shengshu_bot/workbench/server.py、web/src/Modules.tsx 增加弹窗配置、调试及处理栈（FR-011）。

## Phase 7: 验证与收敛
- [X] T020 在 web/e2e 增加跨任务/Scene/参数编排/弹窗 UI 浏览器验收，复用 tests/workbench_fixture_server.py（FR-012）。
- [X] T021 运行全部 pytest、前端测试、构建与浏览器测试并记录 specs/005-workflow-reuse-orchestration/verification.md（SC-001..005）。
- [X] T022 对照全部规格执行 converge，追加并完成遗漏任务；审查差异和安全边界（FR-001..012）。

依赖：T001 → T002 → US1 → US2 → US3 → US4 → 验证。每个故事内先写回归再实现。没有独立子代理授权，按顺序实施；不同测试命令可并行运行，不并行修改共享代码。每个故事先独立验证，再集成，最终范围包含全部四个故事。

## Phase 8: Convergence

首次收敛检查覆盖 12 项 FR、5 项 SC、4 个故事、6 类计划决策及5项宪章原则；发现6组 partial/HIGH，均追加实施，不重写已确认基线。真实设备验收按用户约束留待用户执行，不计为已验证。

- [X] T023 修复并验证 web/src/Modules.tsx 的运行文档、任务选择、视口与聚焦恢复；同名节点状态按任务/工作流/帧隔离（FR-003/011、SC-005，partial）。
- [X] T024 补齐必填无默认参数展示和 automation 临时输入覆盖，增加后端与表单回归（FR-006/007，partial）。
- [X] T025 验证 legacy continuous、显式连续轮次冷却、公平性与错过窗口记录；清理不再使用的定时抢占入口（FR-007，partial）。
- [X] T026 验证多级 Scene 父场景确认、空草稿拒绝、恢复中停止与配置刷新（FR-004/005、SC-002，partial）。
- [X] T027 补齐弹窗接口预检、整链超时、检测失败停止测试，并验证等待预算冻结与已发送动作不重放（FR-008/009/010、SC-004，partial）。
- [X] T028 增加新文档API冲突/路径回归及弹窗配置浏览器用例，在固定生产构建上执行完整验收并记录截图审查（FR-012、SC-005，partial）。

## Phase 9: Convergence

二次检查发现1组 partial/HIGH：任务间引用保护已实现，但 Scene 与弹窗对公共流程的引用未纳入保存预检；覆盖范围仍为12项FR、5项SC、4个故事、6类计划决策及5项宪章原则。

- [X] T029 扩展 src/shengshu_bot/workbench/documents.py 的配置引用预检，覆盖 Scene 返回流程、弹窗处理函数和已保存执行方案的目标参数；增加引用破坏保存回归（FR-002/012，partial）。

## Phase 10: Convergence

截图复核发现1组 partial/HIGH：Scene 画布及保存已复用，但 CatalogPanel 素材栏仍请求任务接口，导致素材列表不可用。

- [X] T030 复用素材接口处理 Scene 目录，在 web/src/CatalogPanel.tsx 切换文档归属，保护仍被 Scene 锚点引用的图片，补齐浏览器断言并重新构建验收（FR-004/012，partial）。
