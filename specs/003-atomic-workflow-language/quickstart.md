# schema v2 快速开始

1. 执行 uv sync --extra dev --extra ocr 和 uv run shengshu-bot doctor。
2. 采集任务模板：uv run shengshu-bot capture-ui task-template --task <task-id>。
3. 采集场景锚点：uv run shengshu-bot capture-ui scene-anchor --scene scene.<完整层级>。
4. 采集场景返回按钮：uv run shengshu-bot capture-ui scene-template --scene scene.<完整层级>，并在同目录 workflows.yaml 中编写共享路线。
5. 调试并保存 OCR：uv run shengshu-bot capture-ui ocr-region --task <task-id>。确认后自动把变量及 ocr/regex 节点合并到 task.yaml 的 workflows.main.steps，并在任务 ocr/ 目录保存完整 schema v2 配方；无需手工复制。
   四种 capture-ui 模式均可追加 --image "D:\path\screen.png" 从 720×1280 本地截图采集；本地图片模式不需要模拟器或 ADB 在线。
6. 使用 recognize 和 dry-run 验证视觉结果，再用 confirm 验证点击。
7. 自定义视觉函数放入 src/shengshu_bot/extensions/tasks/。
8. 最后启动 daemon 验证 waiting、定时窗口和弹窗抢占。

场景 ID 到目录默认映射：

~~~text
scene.boss.national.heavenly
→ assets/scenes/boss/national/heavenly/
~~~

父子关系仍由 scene.yaml.parent 明确声明。
