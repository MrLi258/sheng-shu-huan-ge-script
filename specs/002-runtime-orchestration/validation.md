# 自动验收记录：动态任务运行时、定时调度与弹窗抢占

**验收日期**：2026-08-29  
**验收范围**：FakeDevice、合成图像、可控时钟、配置契约和本地 OCR 环境；未执行真实设备点击。

## 自动验收结果

| 检查项 | 命令/方式 | 结果 |
|---|---|---|
| 完整测试 | `uv run pytest -q` | 82 项全部通过 |
| 覆盖率 | `uv run pytest --cov=shengshu_bot --cov-report=term-missing -q` | 总覆盖率 81% |
| RapidOCR/ONNX | `uv sync --extra dev --extra ocr`、`uv run rapidocr check` | RapidOCR 3.9.2、ONNX Runtime 1.29.0；三个随包本地模型校验成功 |
| 源码编译 | `uv run python -m compileall -q src` | 通过 |
| CLI | `uv run shengshu-bot --help`、`uv run shengshu-bot daemon --help` | `daemon --profile --mode` 正常暴露 |
| 旧接口扫描 | 扫描 `PageState`、`DailySigninTask`、`load_templates`、`VisionEngine.recognize`、`StepDefinition` | 源码、测试和本规格中均未残留 |
| 差异格式 | `git diff --check` | 通过；仅有 Git 的 LF/CRLF 提示，无空白错误 |
| 本地签到清单 | `TaskDefinitionLoader.load(assets/tasks/daily-signin)` | 可加载为 4 个显式 `ActionNodeDefinition` |

pytest 报告了一条 `.pytest_cache` 写入权限警告；它不影响测试执行、测试结果或项目运行，覆盖率文件可正常生成。

## 已覆盖的关键场景

- OCR 中文、全角数字/符号、次数正则、HH:MM:SS、低置信度、缺少捕获组和诊断裁剪。
- Page ID 包含命中、整数比较、`all/any/not`、未知变量失败。
- `2/2 → 1/2 → 0/2` 两轮挑战、零次完成、停滞、硬上限和 OCR 失败零动作。
- 普通任务倒计时等待、到期重新探测、完成跳过和 OCR 失败退避。
- 定时窗口边界、重叠排序、提前完成、截止抢占结果和普通任务重新运行。
- 人工确认期间中断导致旧坐标失效，设备截图/动作串行。
- 弹窗白名单、目录隔离、优先级、dry-run、取消、串行点击和消失验证。
- 已知页面白名单恢复；未知页面零盲点、应用重启及最终失败截图。
- 全链路：倒计时等待 → 普通任务 → 定时抢占 → 弹窗优先 → 定时任务提前完成 → 普通任务重启。

## 真实设备 confirm 验收（待用户执行）

下列项目依赖当前游戏版本的真实 OCR 区域、主页素材和弹窗素材，自动验收不能替代：

1. 复制并填写 `assets/tasks/dynamic-challenge/task.example.yaml`，采集所有页面与动作模板。
2. 以 `confirm` 验证一次 OCR 读取和一次 `progress-loop`，确认每轮剩余次数确实减少。
3. 配置 `config/automation.yaml` 与 `assets/system/home/home.yaml`，验证普通任务倒计时到期后重新探测。
4. 在定时窗口中验证普通任务于安全检查点停止、定时任务提前完成后返回主页。
5. 配置一个真实白名单弹窗，分别在动作前、确认等待和后置轮询期间验证；旧坐标必须作废。
6. 最后验证已知页面恢复和一次可控的应用重启恢复。

以上步骤当前状态为 **待用户验收**，未记录为真实点击通过。建议始终从 `--mode dry-run` 开始，再使用 `--mode confirm`；未单独确认前不要使用 `execute`。
