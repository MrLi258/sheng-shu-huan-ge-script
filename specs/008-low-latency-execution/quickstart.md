# Quickstart: 低延迟执行（Low-Latency Execution）验证指南

**Feature**: 008-low-latency-execution | **Date**: 2026-09-24
**Related**: [spec.md](spec.md) | [contracts/touch-channel.md](contracts/touch-channel.md)

本指南给出从单元测试到真机长稳的端到端验证步骤。原则：先自动测试、再真机只读、后受控动作、最后长稳与挂机；任一步不达标即停留在 `touch_source: "adb"`，不影响现状。

---

## 0. 前置

- 已 `uv sync --extra dev --extra ocr --extra workbench`。
- 雷电模拟器在线，ADB：`D:/software/LDPlayer9/adb.exe`，设备如 `emulator-5556`，分辨率 720×1280。
- 真机验收单台串行（ADB/forward 单例），不与其他真机任务并行。

## 1. 自动化测试（合并门槛）

```powershell
uv run pytest                                   # 全量必须全绿
uv run pytest tests/test_touch_backend.py       # 指令构建/坐标映射/部署
uv run pytest tests/test_fast_touch_device.py   # 回退/不确定不重试/委托
```

预期：全量通过；契约第 8 节 5 条不变量均有用例覆盖。

## 2. 环境自检与 ABI 核对

```powershell
uv run shengshu-bot doctor
& D:/software/LDPlayer9/adb.exe -s emulator-5556 shell getprop ro.product.cpu.abi
```

预期：doctor 全 OK；ABI 与触控二进制匹配（预期 `x86_64`）。不匹配则更换对应 ABI 二进制，不进入下一步。

## 3. 部署与握手（只读，不点击业务）

使用触控验证脚本（在 tasks 中新增 `scripts/verify_touch.py`）：

```powershell
uv run python scripts/verify_touch.py --serial emulator-5556 `
  --adb-path D:/software/LDPlayer9/adb.exe --stage handshake --json
```

预期：
- 成功 push / chmod，启动后读到完整 `v / ^ / $` 头；
- `capability.max_x/max_y` 与 720×1280 成合理比例，坐标映射建立；
- 能力非法或握手失败时脚本以非零码退出、并提示将回退 adb（不得误判成功）。

## 4. 单点/滑动与延迟测量（受控界面）

在**安全、可回收**的界面（如可重复进入的普通页面、避开禁点区/付费区）：

```powershell
uv run python scripts/verify_touch.py --serial emulator-5556 `
  --adb-path D:/software/LDPlayer9/adb.exe --stage actions --json
```

预期：
- tap/swipe 经触控后端生效，落点与预期一致；
- 单次注入延迟进入 <10ms 量级（对照 adb input ~90ms 起）；
- 动作后界面视觉验证仍正常（动作后截图/状态校验未被弱化）。

## 5. 回退验证（情形 B）

```powershell
uv run python scripts/verify_touch.py --serial emulator-5556 `
  --adb-path D:/software/LDPlayer9/adb.exe --stage fallback --json
```

通过停止/阻断触控后端模拟不可用，预期：
- 动作自动经 adb input 完成、不丢失；
- 上报一次 `touch-fallback`，`fallback_count` 增加；
- 全程**仅一次注入**，无重复点击。

## 6. 注入不确定路径验证（情形 C）

```powershell
uv run python scripts/verify_touch.py --serial emulator-5556 `
  --adb-path D:/software/LDPlayer9/adb.exe --stage uncertain --json
```

在写入中途制造断连，预期：
- 抛出 `TouchInjectionError`、保存现场；
- FastTouchDevice **不**回退 adb、**不**重试（无第二次注入）。

## 7. wait-until 轮询验证

```powershell
uv run pytest -k wait_until
```

用确定性帧序列控制条件成立时刻，预期平均尾延迟由 ~0.25s 降到 ~0.1s；on-demand 模式下确认条件求值复用缓存、不产生高频截图（否则该默认仅在 stream 生效）。

## 8. 30 分钟长稳

```powershell
uv run python scripts/longrun_stream.py --serial emulator-5556 `
  --adb-path D:/software/LDPlayer9/adb.exe --duration 1800 --json
```

预期：触控与帧流均稳定，通道 0 失控；触控异常时均成功自动回退；无新增任务失败/漏检。（与挂机争帧流单例，二者择一运行。）

## 9. 正常挂机观察

将真实 config 的 `device.touch_source` 切到 `"minitouch"`，正常挂机 1–2 天，观察：
- 动作节奏是否明显变快、连贯；
- 任务/弹窗成功率不低于优化前；
- `touch-fallback` 是否仅在启动/偶发断连出现；`touch-injection-uncertain` 是否为 0。

## 验收门槛（对应成功标准）

- 注入延迟 <10ms 量级；条件等待平均尾延迟减半。
- 真机连续运行成功率不下降、无新增误操作/漏检。
- 30 分钟长稳 0 失控，异常均成功回退。

## 回滚

将 config 中 `device.touch_source` 改回 `"adb"`（默认）即完全恢复现状；触控后端不再连接，原有路径行为不变。
