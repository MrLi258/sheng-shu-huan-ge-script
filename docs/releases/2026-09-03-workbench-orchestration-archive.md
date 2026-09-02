# 2026-09-03 工作台与调度里程碑归档

归档标签：`archive/2026-09-03-workbench-orchestration`

## 本版本实现

- 执行方案使用 `schema_version: 2`，普通任务通过显式轮次序列和重复次数调度；定时任务保留时间窗口和数字优先级；新增在任务边界检测的随机任务及同轮去重。
- 普通、定时和随机任务支持执行后延时、业务参数、static 完成条件、Popup 权限和主页恢复策略。
- 调度中心可从 Task 的 static 标量变量生成 `complete_when` 模板，并展示方案任务、变量实时值、条件状态、完成来源和整体进度。
- Scene 主页验证与恢复支持方案级总尝试次数，按完整 Scene 列表逐轮重试。
- Popup 白名单和任务允许列表使用可搜索、可折叠的复选框；方案及任务可为公开的 Popup 参数赋值。
- 方案启动和任务边界会同步预检 Popup。处理一个 Popup 后直接全量复扫允许列表，可连续清理同一定义的叠层 Popup，直到页面不存在允许的 Popup。
- 新增 ADB `input-text` 节点，支持清空当前输入框、ASCII 文本输入以及 Enter/Tab 提交。
- 取消设备动作之间强制视觉验证的硬约束；设备动作仍会使旧截图、坐标和视觉结果失效。
- 修复可中断等待的时间边界竞态，Popup checkpoint 耗尽剩余等待时间时不再向 `sleep` 传入负数。
- 工作台增加随机任务创建提示、调度序列编辑、Popup 参数表单和相关状态展示；生产静态资源及 Spec 05 三份 HTML 指南同步更新。
- 本版本包含当前新增的 Popup/Task 工作流布局与元数据；运行时 YAML、截图和模板图片继续遵循 `.gitignore`，作为本机业务数据管理。

## 验证记录

- Python：220 项通过。
- Vitest：11 个测试文件、41 项通过。
- Spec 05 指南校验：7 章、19 类节点、14 张图片、95 个链接通过，完整函数示例通过 Loader/FakeDevice 执行。
- TypeScript 与 Vite 生产构建通过；正在运行的后台曾占用正式静态目录，因此验证构建使用独立输出目录，生成的哈希与当前 `static/index.html` 引用一致。

## 回退方式

查看归档：

```bash
git show archive/2026-09-03-workbench-orchestration
```

临时检出验证：

```bash
git switch --detach archive/2026-09-03-workbench-orchestration
```

从归档创建恢复分支：

```bash
git switch -c recovery/2026-09-03 archive/2026-09-03-workbench-orchestration
```

回退只恢复 Git 管理的代码和文档，不覆盖 `.gitignore` 排除的本机方案、任务素材、日志和截图。
