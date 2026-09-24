# 快速验证：低延迟执行（spec 008）

## 前置

- 设备经 ADB 连接：`adb devices`。
- 依赖已安装：`uv sync --extra dev --extra workbench`。
- 触控二进制已在仓库：`assets/runtime/maatouch/maatouch`。

下文以 `emulator-5556` 为例；adb 不在 PATH 时显式传 `--adb <path>`。

## 1. 握手（只读，不点击）

```powershell
uv run python scripts/verify_touch.py handshake --serial emulator-5556
```

期望：

```text
state: healthy
connected: True
cap: {'max_contacts': 10, 'max_x': 720, 'max_y': 1280, 'max_pressure': 255}
```

真机握手为 `^ 10 720 1280 255` / `$ 255`（无 `v` 行）。

## 2. 动作延迟（会真实点击）

先确认当前界面在选取点为**空白背景**，再：

```powershell
uv run python scripts/verify_touch.py actions --serial emulator-5556 --x 560 --y 520 --yes
```

期望（主机侧写入耗时，毫秒）：

```text
tap_ms: ≈0.0x
swipe_ms: ≈0.0x
```

点击/滑动后截图复核：界面无变化、无弹窗、资源数不变。

## 3. 回退路径（纯逻辑）

```powershell
uv run python scripts/verify_touch.py fallback
```

期望：`inner_taps: 1`、`pass: True`（后端写入前不可用 → adb 恰好注入一次）。

## 4. 不确定路径（纯逻辑）

```powershell
uv run python scripts/verify_touch.py uncertain
```

期望：`raised: True`、`inner_taps: 0`、`pass: True`（写入中途失败 → 不重复注入）。

## 5. 启用并端到端运行

在 `config/config.yaml` 的 `device` 段设置：

```yaml
device:
  touch_source: "maatouch"   # adb=默认兜底；maatouch=常驻触控
```

执行任务或启动 daemon：

```powershell
uv run shengshu-bot run <task> --mode execute
uv run shengshu-bot daemon
```

启动时若 MaaTouch 部署/握手失败，会打印 `[WARN] ... 回退 adb input` 并自动降级，不阻断。

## 6. 长稳观察（30 分钟）

挂机 30 分钟，核对：
- 无重复点击/漏点、任务结果与 adb 通道一致；
- 触控进程被杀后能自动重连，期间动作回退 adb（日志/健康可见 reconnect_count、fallback_count）；
- 主观动作衔接明显变快。

回滚：`touch_source: "adb"` 即完全回到现状。
