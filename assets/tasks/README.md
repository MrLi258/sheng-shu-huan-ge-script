# 任务级视觉素材

每个任务使用独立目录 assets/tasks/<task-id>/。运行时只认 task.yaml.templates 中声明的模板，PNG 可以按人的理解放入任意安全相对目录，例如 states/、actions/、popups/ 或更深的主题目录。

~~~powershell
uv run shengshu-bot capture-ui task-template --task daily-signin
uv run shengshu-bot capture-ui ocr-region --task daily-signin
~~~

- task-template 在确认差异后写入 PNG 和 task.yaml.templates。
- ocr-region 保存到 ocr/<recipe-id>.yaml，只用于调试和复制节点片段。
- .history/<timestamp>/ 保存被覆盖的旧文件。
- 完整截图集中保存到 screenshots/captures/。
