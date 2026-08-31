# 实施与验收记录

日期：2026-08-31（北京时间）。已完成计划的软件实现、仿真回归和生产构建；没有操作真实设备、发布外部内容或创建定时任务。

## 已确认基线与实施流程

完整读取并保留 plan.md，未替换原要求。基线 SHA256：`BF543E074BEB0725B63515403770070808E1E9B614F92BB2C6DD8A53ADD30E06`。
按现有 Spec Kit 补齐 spec.md、data-model.md、tasks.md，执行一致性分析、实施及收敛检查；沿用 constitution 1.0.0。没有重新启动交互澄清、人工审批或 taskstoissues。项目没有 extensions.yml hooks。

工作区原有修改保留，未 reset、提交或推送；生产静态资源通过现有 Vite 构建更新。

## 需求与验证映射

| 范围 | 实际实现 | 验证证据 |
|---|---|---|
| FR-001..003 / US1 | 工作流标量签名、独立调用帧、跨任务素材归属、显式输出映射、旧本地调用兼容；调用目录及参数编辑；固定依赖文档；任务/工作流/帧限定事件 | test_workflow_reuse.py：三个调用者、缺参/类型/环、同名资源、旧 return、固定版本、引用保护；浏览器跨任务输入3返回4 |
| FR-004..005 / US2 | Scene 返回流程及素材使用共享编辑器和文档服务；版本/备份/锚点保护；逐级确认父场景、主页强交接、有界恢复和停止 | test_scene_workbench.py、test_schema_v2.py；浏览器创建/编辑/保存/调试 Scene、锚点删除被拒绝 |
| FR-006..007 / US3 | 用户参数声明和共享表单；方案勾选排序、once/continuous、保存参数、临时覆盖；边界定时、错过窗口记录、失败冷却 | test_orchestration.py、test_orchestration_documents.py；必填无默认表单；编排保存顺序和参数浏览器测试 |
| FR-008..010 / US4 | 只读检测线程、稳定证据/出现周期、最新批次优先；同步嵌套、独立帧、限深限时、停止；等待预算冻结、视觉失效、不重放动作 | test_nested_popups.py：A1/B4/C7/B5/B6/A2/A3/task，过期/重复/冷却/暂停/超时/监测失败/停止及旧坐标与已发送点击检查 |
| FR-011..012 / SC-005 | 弹窗管理和共享调试入口、调用栈/处理栈、定位和独立视口；安全保存、目录限制、运行版本 | 文档API冲突/非法资源测试；浏览器暂停跨模块、任务选择隔离、参数/视口恢复、真正关闭页面安全停止 |

额外收敛修复：已保存 Scene、弹窗及执行方案对公共流程的引用保护；同任务多定时条目按条目取参；冷却期出现的弹窗延后处理而不永久丢弃；旧页面连接延迟断开不误停新会话。Scene 素材栏请求错误由截图检查发现，修复后增加浏览器断言。

## 最终执行结果

| 命令 | 结果 |
|---|---|
| `.venv/Scripts/python.exe -X utf8 -m pytest -q --tb=short` | 115 项通过 |
| `npm test`（web） | 17 项通过，6 个测试文件 |
| `npm run build`（web） | TypeScript + Vite 生产构建通过 |
| `npx playwright test --workers=1`（web） | 26 项通过，最后一次完整运行 35.5 秒 |
| `git diff --check` | 通过 |

浏览器服务器配置：`WORKBENCH_E2E_COMMAND=..\.venv\Scripts\python.exe ..\tests\workbench_fixture_server.py`，`WORKBENCH_E2E_PORT=8879`。临时目录、合成图片与 FakeDevice；未连接 ADB。最终测试期间未重建静态资源。

最终构建：`index-n3_Z5RD8.js`（576,828 字节）、`index-B5g4lBJ-.css`（38,716 字节）。没有增加图布局、弹窗或运行引擎依赖。

## 浏览器及截图复核

最终图像保存在本目录 acceptance/，均为合成测试数据。已实际查看节点字体/边框/分类色、Scene 归属、表单与操作按钮，未仅以断言通过代替视觉检查。

- `cross-task-interface.png`：目标任务/工作流选择器，沿用紧凑分类卡片。
- `scene-shared-editor.png`：Scene 明确归属、素材列表、返回流程及保存结果；原来的任务ID报错已消除。
- `debug-canvas-parity.png`：调试/编辑器节点样式、连线及分类覆盖一致。
- `reuse-debug-snapshot.png`：业务参数和启动版本选择，状态徽标独立。
- `automation-parameters.png`：任务勾选、上下排序和业务参数。
- `popup-debug-entry.png`：弹窗白名单、独立流程调试入口；示例 main 是空流程，因此画布为空。
- `compact-workflow.png`：长 ID、多层控制结构与折叠。另有自动化检查 200 节点、五层嵌套、20节点紧凑高度、无穿卡片连线与小屏插入浮层。

## 限制与待用户验证

- 真实游戏任务、实际模板识别率、弹窗遮挡及真实设备动作未验证。按已确认计划，由用户先 dry-run、再 confirm、最后显式 execute 在测试设备验收；不能将 FakeDevice 通过等同于真实游戏验证完成。
- 工作台模块内切换保留会话；浏览器关闭/刷新或真实断连仍安全停止，不提供跨进程恢复。
- 工作流定义与调用依赖在启动时固定；模板图片仍走现有文件读取机制，不宣称冻结磁盘图片内容。
- 构建有大于500KB的打包提示；测试有 Starlette/httpx 弃用提示、CapturePanel act 提示。Windows 浏览器断连接口出现一次 Proactor WinError10054 诊断输出，所有连接关闭安全停止与后续测试均通过。没有隐藏这些提示或放宽业务断言。

## 最终一致性与收敛

检查12项功能需求、5项成功标准、4个用户故事、6组计划决策及5项宪章原则。追加的 T023..T030 已实现并验证。软件实现和仿真验收范围无剩余阻塞；真实设备验证明确留给用户，不虚假勾选。最终 converge 不追加空阶段，也不改写已确认 plan.md。
