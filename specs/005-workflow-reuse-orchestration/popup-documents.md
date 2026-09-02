# 弹窗文档

弹窗与 Task、Scene 一样是独立工作流文档。每个弹窗保存在 `assets/interrupts/<popup-id>/`，其中 `interrupt.yaml` 保存检测设置，`workflows.yaml` 保存处理工作流，`workflows.workflow.json` 保存画布布局；采集的图片、OCR 配方和滑动记录也位于该目录。

在“任务与素材”选择 Popup 后，可从同一采集模式下拉框采集 anchor、template、OCR 或 swipe。Scene 与 Popup 的多个 anchor 均可选择 `ALL`（全部命中）或 `ANY`（任一命中），未设置时使用 `ALL`，所有 anchor 必须在同一帧内判断。

新弹窗自带空的 `main` 工作流，但默认不绑定处理工作流。完成 anchor 和工作流配置后才能加入有效白名单。旧式 `task + workflow` 弹窗文件不会迁移或运行，工作台会提示手动重建。

`/api/v1/popups` 会逐个返回 `runnable` 和不可运行 `reason`，因此一个损坏的弹窗不会隐藏其他弹窗。调度中心使用可折叠复选框选择方案白名单；支持搜索、全选和清空，草稿或错误弹窗保持可见但不可勾选。任务默认继承方案白名单，切换为自定义后只能选择其中的子集。

已经被任一方案白名单或任务条目引用的弹窗，不能取消全部 anchor 或解除处理工作流；应先从方案和任务复选框中移除并保存。运行时继续使用启动时快照，编辑不会改变活动处理栈。
