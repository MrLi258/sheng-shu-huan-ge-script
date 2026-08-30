# 场景素材与共享返回路线

每个场景目录包含：

~~~text
scene.yaml       # 场景 ID、父场景、锚点和 return_workflow
workflows.yaml   # 场景自己的共享返回动作链、变量和模板
anchors/         # 场景识别图片
actions/         # 返回路线按钮图片
~~~

父子同时命中取最深叶子；无包含关系的叶子同时命中才算歧义。返回主页时直接执行当前叶子场景相邻 workflows.yaml 中由 return_workflow 指定的工作流，普通任务不需要复制返回路线。

~~~powershell
uv run shengshu-bot capture-ui scene-anchor --scene scene.boss
uv run shengshu-bot capture-ui scene-template --scene scene.boss
~~~
