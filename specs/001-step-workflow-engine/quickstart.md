# 快速验证：任务步骤工作流引擎

## 1. 环境准备

```powershell
uv sync --extra dev
Copy-Item config/config.example.yaml config/config.yaml
& "D:\software\LDPlayer9\adb.exe" devices -l
```

在本地配置中填写实际 ADB 路径、serial、游戏包名，并保持 `720×1280` 竖屏。不要提交 `config/config.yaml`。

## 2. 创建签到任务本地清单

```powershell
Copy-Item assets/tasks/daily-signin/task.example.yaml assets/tasks/daily-signin/task.yaml
```

任务目录结构为：

```text
assets/tasks/daily-signin/
├── task.yaml
├── task.example.yaml
├── pages/       # 只识别页面，不点击
└── actions/     # 只定位当前步骤允许的动作
```

## 3. 采集并验证素材

在模拟器中手动打开相应页面，分别采集页面锚点和动作目标：

```powershell
uv run shengshu-bot capture-ui --task daily-signin --role page-anchor
uv run shengshu-bot capture-ui --task daily-signin --role action-target
uv run shengshu-bot recognize --task daily-signin
```

把生成的文件名填写到本地 `task.yaml`。页面识别允许父页面和内嵌页面同时命中；工作流只检查当前步骤预期 Page ID 是否位于命中集合。`unknown` 不能进入真实动作验证。

## 4. 自动化测试

```powershell
uv run pytest
```

测试应覆盖清单校验、页面零命中与多命中、素材隔离、click/swipe 安全、有序步骤、重试超时、取消、already-done、分辨率变化和设备失败。

## 5. 真实设备验收

```powershell
uv run shengshu-bot doctor
uv run shengshu-bot run daily-signin --mode dry-run
uv run shengshu-bot run daily-signin --mode confirm
```

逐项确认：上一步骤后置页面成功后下一步骤才开始；预期页面未命中时零动作；父子页面同时命中不阻断预期步骤；取消立即停止；超时、断线和分辨率变化保存诊断现场。

只有完整任务已经依次通过 `dry-run` 和 `confirm`、禁点区域配置完成，并且用户再次明确授权后，才验证 `execute`。不得由测试或程序自动从 confirm 升级为 execute。验收结果记录到 `validation.md`。
