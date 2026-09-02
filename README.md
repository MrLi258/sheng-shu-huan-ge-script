# 圣树唤歌自动化框架

> Spec 04 已提供本地可视化开发与运行工作台。自动化测试和真实设备验收分开记录，详见 [实施状态](specs/004-visual-workflow-editor/resumption-audit.md)。真实游戏动作须先 dry-run，再逐次 confirm。

这是面向单设备、单账号、720×1280 竖屏环境的 Python 自动化框架。运行时只接受 schema_version 2：

~~~text
CLI → task.yaml → TaskDefinitionLoader → WorkflowExecutor
    → OCR / regex / match / 自定义视觉函数
    → click / swipe
~~~

旧版 PageDefinition、Reader、probe、progress-loop、复合 Action 和独立主页恢复器已删除，不提供兼容分支。

## 环境准备

~~~powershell
uv sync --extra dev --extra ocr --extra workbench
Copy-Item config/config.example.yaml config/config.yaml
uv run shengshu-bot doctor
~~~

在 config/config.yaml 中填写雷电的 ADB serial、ADB 路径和游戏包名。分辨率必须为 720×1280。

## 命令

推荐在本地可视化工作台中完成环境检查、任务创建、素材采集、工作流编辑、模板识别和断点调试：

~~~powershell
uv run shengshu-bot workbench
uv run shengshu-bot workbench --task daily-activity-exp
~~~

工作台只监听 `127.0.0.1`，`task.yaml` 仍是唯一运行配置，CLI 全部保留。节点属性面板会显示所有可配置参数、必填性、默认值、范围和说明。execute 模式需要重新输入完整任务 ID 才能解锁一次运行。

~~~powershell
uv run shengshu-bot capture-ui task-template --task daily-signin
uv run shengshu-bot capture-ui scene-anchor --scene scene.home
uv run shengshu-bot capture-ui scene-template --scene scene.boss
uv run shengshu-bot capture-ui ocr-region --task daily-signin
uv run shengshu-bot recognize --task daily-signin
uv run shengshu-bot run daily-signin --mode confirm
uv run shengshu-bot daemon --profile default --mode confirm
~~~

task-template 更新任务 templates；scene-anchor 创建场景或追加锚点；scene-template 更新场景自己的 workflows.yaml 模板；ocr-region 实时显示 OCR 和正则结果，确认后自动把变量及 ocr/regex 节点合并进 task.yaml，并在任务 ocr/ 目录保存完整 schema v2 配方。重复 ID 会更新原节点；覆盖前保存 .history 备份。

四种采集模式都可以加上 <code>--image</code>，直接从已经截取的 720×1280 本地图片采集，适合瞬时页面；此模式不会初始化或连接 ADB：

~~~powershell
uv run shengshu-bot capture-ui task-template --task daily-signin --image "D:\screenshots\popup.png"
uv run shengshu-bot capture-ui scene-anchor --scene scene.daily-activity --image "D:\screenshots\daily.png"
uv run shengshu-bot capture-ui scene-template --scene scene.daily-activity --image "D:\screenshots\daily.png"
uv run shengshu-bot capture-ui ocr-region --task daily-activity-exp --image "D:\screenshots\count.png"
~~~

省略 <code>--image</code> 时保持原行为，从当前 ADB 设备实时截图。路径包含空格时必须使用双引号。

## schema v2

任务位于 assets/tasks/<task-id>/task.yaml。变量可以按任务任意增删，但必须预先声明并保持强类型。main 是唯一调度入口，其他命名工作流通过 call-workflow 复用。

支持的节点：

- 数据：set、ocr、regex、match
- 动作：click、swipe、sleep
- 控制：assert、wait-until、if、while、break、continue
- 组合：call-workflow、call、return、fail、noop

完整语法、契约和示例见 [004 快速开始](specs/004-visual-workflow-editor/quickstart.md)、[YAML 配置手册](specs/004-visual-workflow-editor/yaml-configuration-guide.html) 与 [可视化工作台手册](specs/004-visual-workflow-editor/workbench-user-guide.html)。

## 自定义视觉函数

自定义函数放在 src/shengshu_bot/extensions/tasks/，每个 Python 模块会自动发现。函数只能读取截图、任务素材和变量并返回视觉结果，不能访问 ADB。输出字段完全由函数自己定义，不存在固定的 checked_count。

YAML 的 outputs 左侧是函数返回字段，右侧是任务变量：

~~~yaml
- id: locate-signin
  type: call
  function: locate-current-signin-cell
  outputs:
    target_point: signin_point
    checked_days: signed_days
~~~

如果函数只需要返回坐标，只声明 target_point 即可。完整 Python 注册示例见 Spec 04 的 YAML 配置手册中视觉扩展函数章节。

## 安全

默认模式是 confirm。dry-run 不执行设备动作，execute 才会自动操作。全局和任务级 forbidden_regions 都可省略；省略表示没有该层禁区。未知页面不得盲点，点击或滑动后必须通过新截图完成视觉验证。

游戏自动化可能违反游戏规则。请勿用于批量账号、验证码规避、付费操作或风控绕过。

工作流画布的快捷键配置、跨任务节点复制与撤销规则见 [快捷键与节点复用指南](specs/005-workflow-reuse-orchestration/editor-shortcuts.md)。
