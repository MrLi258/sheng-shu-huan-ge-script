# Spec 04 快速开始

## 启动

```powershell
uv sync --extra dev --extra ocr --extra workbench
uv run shengshu-bot workbench --task daily-activity-exp
```

只有首次尚无本地配置时才复制 config/config.example.yaml，已有配置不要覆盖。服务只监听127.0.0.1；--no-open时用终端打印的完整地址打开。

## 从零创建一个工作流

1. 环境与设备 → 运行doctor，确认ADB、serial、720×1280。
2. 顶部创建任务：输入小写连字符ID与中文名。
3. 任务与素材：选task-template，ADB截图或上传720×1280图片，红框裁模板、蓝框定搜索范围，预览后确认保存。
4. 工作流编辑器重新加载：声明变量，拖入节点，配置右侧全部参数；if/while进入子画布。
5. 校验并保存：检查结构与文本差异，确认后写task.yaml并备份.history。
6. 模板识别：先用保存参数验证；临时region/threshold满意后另行预览应用。
7. 运行与调试：先dry-run，再confirm与断点；核对截图/模板框/坐标后才确认。
8. execute需再次输入任务ID与当前serial，仅本次有效。
9. 调度中心：选择profile，启动/暂停/停止；交互调试前先暂停daemon。

## 三份独立手册

- [完整 YAML 规则与18类节点参数](yaml-configuration-guide.html)
- [工作流编辑器逐步操作](workflow-editor-guide.html)
- [环境、采集、识别、调试与调度](workbench-user-guide.html)

## 自动化验收

```powershell
uv run pytest
pnpm --dir web test
pnpm --dir web build
pnpm --dir web exec playwright test
uv run shengshu-bot workbench --help
uv run shengshu-bot doctor
git diff --check
```

浏览器测试使用 tests/workbench_fixture_server.py：临时任务、合成截图和FakeDevice，不连接真实游戏。
真实设备验收不能由仿真替代，仍需按doctor→采集→recognize→dry-run→confirm→单次安全execute→daemon完成。
当前结果与待验收项见[实施记录](resumption-audit.md)。
