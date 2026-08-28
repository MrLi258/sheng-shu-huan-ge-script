# 《圣树唤歌》日常自动化框架

这是一个面向个人单设备的安全自动化框架：通过 ADB 获取游戏画面、使用 OpenCV 判断页面，再由有限状态机执行经过确认的点击。首版针对雷电模拟器、`720×1280` 竖屏和“每日签到”。它不修改 APK、不读取游戏内存，也不绕过验证码或风控。

> 使用前请确认游戏用户协议允许相关行为。请勿用于批量账号、竞技刷分、验证码处理、风控规避或其他破坏公平性的用途。即使只模拟普通点击，也可能带来账号处罚风险。

## 1. 环境准备

需要 Windows、[uv](https://docs.astral.sh/uv/) 和雷电模拟器。雷电已经自带 `adb.exe`，通常不需要另外安装 Android Platform Tools；只有在不使用模拟器自带 ADB 时才需要单独安装。项目要求 Python 3.12，uv 会自动创建隔离环境：

```powershell
uv sync --extra dev
Copy-Item config/config.example.yaml config/config.yaml
```

在雷电模拟器设置中把“ADB 调试”设为“开启本地连接”，把分辨率固定为竖屏 `720×1280`，点击“保存设置”，然后重启并真正进入需要挂机的安卓实例。仅打开雷电设置或多开器，不代表安卓实例已经启动。

先找到雷电安装目录中的 `adb.exe`。本机当前安装路径是 `D:\software\LDPlayer9\adb.exe`；其他电脑以实际安装目录为准。PowerShell 调用带路径的程序需要使用 `&`：

```powershell
& "D:\software\LDPlayer9\adb.exe" devices
```

看到类似下面的输出才表示设备已经连接：

```text
List of devices attached
emulator-5554    device
```

也可能显示 `127.0.0.1:5555` 等地址，以实际输出为准。如果列表为空，依次检查：具体安卓实例是否已进入桌面、ADB 设置是否已保存、修改设置后是否重启了该实例。必要时可尝试本地连接，然后再次查看：

```powershell
& "D:\software\LDPlayer9\adb.exe" connect 127.0.0.1:5555
& "D:\software\LDPlayer9\adb.exe" devices
```

不要使用 `C:\leidian\remote\bin\adb.exe`；它属于雷电远程组件，不是本机雷电 9 实例的首选 ADB。

在 `config/config.yaml` 的 `adb_path` 填写雷电 `adb.exe` 的绝对路径，把 `serial` 改成 `devices` 输出的实际设备标识，并把 `package_name` 改成游戏实际包名。路径建议在 YAML 中使用正斜杠，例如 `D:/software/LDPlayer9/adb.exe`。查看当前前台应用时也要使用同一个 ADB 和同一个 serial：

```powershell
& "D:\software\LDPlayer9\adb.exe" -s 127.0.0.1:5555 shell dumpsys window | Select-String mCurrentFocus
```

本地 `config/config.yaml` 已被忽略，不会进入版本库。

## 2. 测试方法

### 自动测试（不需要模拟器）

```powershell
uv run pytest
uv run pytest --cov=shengshu_bot --cov-report=term-missing
```

测试使用假设备和合成图片，覆盖 ADB serial 隔离、局部模板匹配、分辨率拒绝、正常签到、已经签到、只识别模式、取消确认、安全禁点、未知页面超时、断线及 CLI 错误。自动测试不会连接或操作真实设备。

### 真实设备测试

第一步，诊断环境：

```powershell
uv run shengshu-bot doctor
```

所有项目应显示 `[OK]`。尤其需要确认设备在线、包名有效、分辨率为 `720x1280`。

第二步，在雷电中手动打开对应页面，然后启动可视化采集器：

```powershell
uv run shengshu-bot capture-ui
```

采集器会自动截取当前模拟器画面并弹出窗口。在左侧画面上按住鼠标拖动，框选稳定且有辨识度的按钮或图标；右侧填写仅含英文、数字、横线或下划线的模板名称，选择页面状态，必要时调整搜索区域外扩像素和匹配阈值，然后点击“保存模板”。坐标会自动换算，不需要人工测量。默认外扩 80 像素作为以后识别时的搜索区域。

每采集一个状态，都先在模拟器中手动切换到相应页面，再重新运行一次 `capture-ui`：

- 首页签到入口：状态选择 `home`。
- 可以领取的签到按钮：状态选择 `signin_available`。
- 已经签到的标志：状态选择 `signin_done`。
- 奖励弹窗的确定或关闭按钮：状态选择 `reward_popup`。

模板名称示例为 `home-signin-entry`、`signin-claim`、`signin-done` 和 `reward-close`。采集后会自动生成模板 PNG、YAML 元数据和一张完整现场截图。

#### 可视化采集器字段说明

| 字段 | 用途 | 建议 |
|---|---|---|
| 模板名称 | 同时作为 PNG 与 YAML 文件名 | 使用能表达页面和动作的英文名，例如 `signin-claim` |
| 页面状态 | 告诉状态机命中模板时当前所在页面 | 按上面的状态映射选择，不要使用 `unknown` |
| 搜索区域外扩像素 | 在框选区域周围扩展后续搜索范围 | 默认 `80`；按钮可能轻微移动时适当增大 |
| 匹配阈值 | 判定模板命中的最低相似度 | 默认 `0.86`；优先改进裁剪，不建议低于 `0.75` |

拖框时应保留按钮或图标的稳定轮廓，但不要包含倒计时、玩家昵称、随机数字、角色动画和大面积动态背景。窗口会显示换算后的原图坐标和模板尺寸；重复使用同一个名称保存会覆盖对应模板，因此修改已有模板前应确认名称。

开发阶段推荐采用以下闭环：

1. 手动进入目标游戏页面。
2. 运行 `capture-ui`，框选一个能够唯一识别该状态的元素。
3. 保持页面不动并运行 `recognize`，确认状态、名称和置信度正确。
4. 切换到相似页面再次运行 `recognize`，确认不会误识别。
5. 先用 `dry-run` 验证动作，再用默认 `confirm` 模式验证真实点击。

可视化采集器只截取 Android 画面，不包含雷电标题栏和右侧工具栏；无论采集窗口如何缩放，保存的坐标和模板都基于原始 `720×1280` 截图。

原有的纯命令行采集方式仍然保留，适合已经知道坐标或需要批处理时使用。`--rect` 是模板在完整截图上的像素矩形，依次为左、上、右、下：

```powershell
uv run shengshu-bot capture home-signin-entry --state home --rect 520 120 690 230 --region 0.65 0.00 1.00 0.30
uv run shengshu-bot capture signin-claim --state signin_available --rect 220 1050 500 1180 --region 0.20 0.65 0.80 1.00
uv run shengshu-bot capture signin-done --state signin_done --rect 220 1050 500 1180 --region 0.20 0.65 0.80 1.00
uv run shengshu-bot capture reward-close --state reward_popup --rect 300 1080 420 1210 --region 0.25 0.60 0.75 1.00
```

示例坐标只是格式演示，不能直接用于真实游戏。采集命令同时保存 `screenshots/captures/*-full.png`，可据此核对矩形。生成的 PNG 和 YAML 默认不会提交。

第三步，在每个页面验证识别，不执行点击：

```powershell
uv run shengshu-bot recognize
```

输出应是页面状态、模板名和置信度。若显示 `unknown`，重新裁剪稳定特征，或微调模板 YAML 的搜索区域和阈值；不要单纯把阈值降得很低。

第四步，以默认的逐次确认模式运行：

```powershell
uv run shengshu-bot run daily-signin
```

每次点击前输入 `y` 才会执行，其他输入立即取消。确认流程稳定后，可以显式使用 `--mode execute` 自动执行；`--mode dry-run` 只报告首次可执行动作。未知画面绝不会点击。

## 3. 日志、失败恢复与安全配置

- 日志：`logs/shengshu-bot.log`
- 失败现场：`screenshots/failures/`
- 原始采集截图：`screenshots/captures/`
- 模板和元数据：`assets/templates/`

状态机只点击成功识别的模板中心，每次点击后重新截图确认。超时或识别失败会停止并保存现场。`config/config.yaml` 中的 `forbidden_regions` 使用 `0..1` 归一化坐标，凡是付费、钻石消费或不可逆操作区域都应加入；禁区优先级高于确认和自动执行模式。

CLI 均可临时覆盖设备序列号：

```powershell
uv run shengshu-bot --serial 127.0.0.1:5555 doctor
```

当前仅支持一个设备和一个账号。云手机可在后续通过同一个 `AndroidDevice` 接口接入，无需改变签到任务。

## 4. GitHub Spec Kit 开发流程

项目使用 Git 管理代码，并使用 GitHub Spec Kit 管理后续功能规格。`.specify/memory/constitution.md` 是项目开发原则；每个独立功能在 `specs/` 下维护需求、计划和任务。

Codex 的推荐顺序是：

```text
$speckit-constitution
$speckit-specify
$speckit-clarify
$speckit-plan
$speckit-tasks
$speckit-analyze
$speckit-implement
```

开发新日常任务时，先描述用户目标和验收标准生成 spec，再生成技术计划与任务清单，最后实施。代码变更必须保持 `uv run pytest` 通过；真实设备操作先经过 `dry-run` 和 `confirm`，不允许在未知页面盲点。
