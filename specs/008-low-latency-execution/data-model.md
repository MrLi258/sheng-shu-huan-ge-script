# Data Model: 低延迟执行（Low-Latency Execution）

**Date**: 2026-09-24 | **Spec**: [spec.md](spec.md) | **Research**: [research.md](research.md)

本文件描述新增触控能力的实体、字段、状态迁移与装配关系。命名与现有 `device.py` / `frame.py` 对齐；触控后端与帧源在结构上对称、在运行时相互独立。

---

## 实体总览

```text
AndroidDevice (ABC, 既有)
├── AdbDevice                 既有：adb 命令实现（含 tap/swipe/screenshot...）
├── SynchronizedDevice        既有：串行锁装饰器
├── FakeDevice                既有：测试用
└── FastTouchDevice           新增：触控加速装饰器
        ├── inner: AndroidDevice            （通常是 AdbDevice）
        └── backend: TouchBackend | None    （常驻触控，MinitouchBackend）

TouchBackend (Protocol, 新增)
└── MinitouchBackend          新增：部署/连接/保活/重连/指令封装
        ├── capability: TouchCapability
        ├── stats: TouchStats
        └── health: TouchHealth
```

---

## 实体定义

### TouchCapability（触控能力，来自启动头 `^`）

- **max_contacts**: int —— 最大同时手指数。
- **max_x**: int —— 触控面板 X 分辨率（用于坐标映射）。
- **max_y**: int —— 触控面板 Y 分辨率。
- **max_pressure**: int —— 最大压力（用于安全压力值）。
- **pid**: int | None —— 设备端进程 pid（来自 `$`）。
- 校验：max_x/max_y 必须为正，且与屏幕分辨率成合理比例；否则判定能力不可信、不启用后端。

### TouchHealth（连接健康状态，与 frame.StreamHealth 对称）

- **state**: str —— `starting | healthy | reconnecting | fallback | stopped`。
- **connected**: bool —— TCP 是否连接。
- **last_command_at**: float —— 最近一次成功写入时刻（用于静默/活性判断）。
- **reconnect_count**: int —— 累计重连次数。
- **fallback_count**: int —— 因不可用回退 adb 的次数。

### TouchStats（可观测计数）

- **deploy_count / command_count / commit_count**: int
- **fallback_count**: int —— 情形 B（确认未注入）回退次数。
- **uncertain_count**: int —— 情形 C（注入不确定、fail-closed）次数。
- **reconnect_count**: int
- 经事件通道上报（与帧源 stats 同风格），便于核对稳定性是否回退。

### TouchBackend（协议）

- `start() -> TouchBackend`：部署并连接（幂等）。
- `tap(x: int, y: int) -> None`
- `swipe(x1, y1, x2, y2, duration_ms: int) -> None`
- `health() -> TouchHealth` / `stats() -> TouchStats`
- `close(timeout: float) -> None`
- 契约：连接不健康时，方法在**写入前**抛出 `TouchUnavailable`（情形 B，可安全回退）；写入中途失败抛出 `TouchInjectionError`（情形 C，不可重试）。

### MinitouchBackend（TouchBackend 实现）

- 构造参数：serial、adb_path、screen width/height、assets_dir（默认 `assets/runtime/minitouch`）、socket_name（默认 `minitouch`）、事件回调、clock。
- 内部组件：
  - **部署** `_deploy()`：push `minitouch` → `/data/local/tmp/minitouch`，`chmod 777`。
  - **连接** `_open_connection()`：pkill 旧进程 → 启动 `minitouch -n <socket>`（自动选输入设备）→ `adb forward tcp:<port> localabstract:<name>` → TCP 连接 → 读 `v/^/$` 握手 → 解析 TouchCapability、建立坐标映射。
  - **后台线程**：保活、看门狗（静默/断连检测）、自动重连；重连期间标记 `reconnecting`，动作按情形 B 回退。
  - **指令构建**：纯函数把 tap/swipe 转成 minitouch 文本（含坐标映射、pressure、commit、短按/插值），便于单测。
  - **清理**：`forward --remove`、`pkill minitouch`。

### FastTouchDevice（AndroidDevice 装饰器）

- **inner**: AndroidDevice —— 被装饰设备（AdbDevice）。
- **backend**: TouchBackend | None —— 常驻触控；None 时完全等同 inner。
- **tap(x, y)**：
  1. backend 健康 → `backend.tap()`；写入完整返回即成功（情形 A）。
  2. 抛 `TouchUnavailable`（写入前，情形 B）→ `inner.tap()`，记录 fallback。
  3. 抛 `TouchInjectionError`（写入中途，情形 C）→ **直接上抛，不调用 inner、不重试**。
- **swipe(...)**：同 tap 的三分支。
- **screenshot / is_online / input_text / start_app / stop_app / display_size**：直接委托 inner（触控装饰器不改变其他能力）。
- 生命周期：`start()` 启动 backend（若配置启用）、`close()` 关闭 backend；未启用时为空操作。

### TouchInjectionError / TouchUnavailable（异常）

- **TouchUnavailable**：通道当前不可用且**尚未注入**，调用方可安全改用其他方式（情形 B）。
- **TouchInjectionError**：注入结果不确定（情形 C），调用方**不得**重试或换通道，按 fail-closed 处理并保存现场。

---

## 触控后端状态机

```text
            start()
              │
              ▼
        [ deploying ] ──失败──► [ failed ] ──(动作回退 adb)
              │ 成功                    ▲
              ▼                         │ 重连耗尽(短暂)
        [ connecting ] ──握手失败──────►┘
              │ 握手成功
              ▼
        ┌─────────────── healthy ◄──────────┐
        │  tap/swipe 正常（情形 A）          │
        │                                    │
   断连/看门狗触发                            │ 重连成功
        ▼                                    │
   [ reconnecting ] ─────────────────────────┘
        │ 动作在此期间 → TouchUnavailable → 回退 adb（情形 B）
        │ 重连反复失败
        ▼
   [ fallback ] 本周期动作全部走 adb；后台继续尝试恢复 → healthy
              │
           close()
              ▼
         [ stopped ]
```

- 任何状态下，**写入中途**的连接中断都进入情形 C（fail-closed），而非简单回退。

---

## 装配关系

- **CLI / daemon / runs / server** 统一通过一个装配函数构建设备链，避免多处重复：

```text
AdbDevice(serial, adb_path)
   └─(若 device.touch_source = "minitouch") FastTouchDevice(inner=AdbDevice, backend=MinitouchBackend(...))
        └─ SynchronizedDevice(...)   # 锁始终在最外层
```

- 帧源 `build_frame_source(...)` 独立构建，与触控后端互不持有；二者各自连接/回退/重连。
- 生命周期：设备装饰器与帧源作为常驻资源，随 context/daon 启动而 start、退出时 close；FakeDevice / dry-run 路径不启用真实后端。

---

## 配置项（实体）

- **device.touch_source**: `"adb" | "minitouch"`，默认 `"adb"`（兜底、行为同现状）；真机验证长稳后再在真实 config 切 `"minitouch"`。
- **device.touch_assets**（默认 `assets/runtime/minitouch`）。
- 真实 config 不入库；`config/*.example.yaml` 记录示例。

---

## 校验规则汇总

- 启动头能力值非法（max_x/max_y ≤ 0 或不可信）→ 不启用、回退 adb。
- 坐标映射结果必须落在 [0, max_x]/[0, max_y]；越界即视为映射错误、回退 adb。
- 仅情形 B 允许自动回退；情形 C 禁止第二次注入。
- 装饰器不得改变 screenshot 等其他方法语义；未配置 backend 时与 inner 行为一致。
