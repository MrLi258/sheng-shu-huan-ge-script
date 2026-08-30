# 快速验证：动态任务运行时、定时调度与弹窗抢占

## 1. 安装与自动测试

```powershell
uv sync --extra dev --extra ocr
uv run pytest
uv run python -m compileall -q src
```

OCR 依赖使用可选 extra；不运行 OCR 任务时，现有固定动作任务仍可启动。
默认模型随 `rapidocr` 包部署；使用自定义模型时在 `config/config.yaml` 配置本地 RapidOCR YAML 的 `ocr.config_path`，再运行 `uv run shengshu-bot doctor` 验证依赖和配置文件；运行时不得自动联网下载。

## 2. 验证任务清单

复制扩展示例任务并采集页面、动作及 OCR 区域。先运行：

```powershell
uv run shengshu-bot recognize --task dynamic-challenge
uv run shengshu-bot run dynamic-challenge --mode dry-run
```

预期：读取失败或完成状态不会产生点击；可运行状态只报告下一动作。

## 3. 验证普通调度

```powershell
Copy-Item config/automation.example.yaml config/automation.yaml
uv run shengshu-bot daemon --profile default --mode dry-run
```

预期：倒计时任务被标记 waiting；候选时间到达后先重新探测；其他任务继续被选择。

## 4. FakeDevice 集成场景

自动测试必须覆盖：

1. `剩余次数：2/2 → 1/2 → 0/2`，循环两次后完成。
2. `00:23:36` 等待，到期仍显示倒计时则继续等待。
3. 普通任务被定时窗口抢占，回主页后定时任务提前完成，再重启普通任务。
4. 动作定位后出现弹窗，旧坐标失效，弹窗清除后重新定位。
5. 主页恢复失败后重启应用；仍失败则停止调度器。

## 5. 真实设备 confirm 验收

按顺序验证 OCR 单次读取、一次进度循环、普通调度、定时抢占、单个弹窗和连续弹窗。所有步骤使用 `confirm`，不在本功能自动启用 `execute`。失败时检查 `screenshots/failures/` 和日志，确保不包含敏感信息。
