# 技术调研：低延迟执行（spec 008）

## 决策 1：常驻触控实现 —— MaaTouch（app_process + stdin/stdout）

**Decision**：采用 MaaTouch（MaaAssistantArknights/MaaTouch），release 产物为单个跨 ABI 的 dex/APK，经 `app_process` 常驻运行，主机通过持久进程 stdin/stdout 通信。

**Rationale**：
- openstf/minitouch 仓库**仅含 jni 源码**：`libs/` 不存在、GitHub Releases 为空（jsdelivr 所见 1.0.0–1.3.0 仅为源码 tag），无预编译二进制；自行 NDK 编译构建链重、跨 ABI 维护成本高。
- MaaTouch 是活跃维护的"minitouch 输入协议安卓原生实现"，release v1.1.0 提供一个 13.7KB 的 dex/APK（跨 ABI，不依赖 CPU 架构）。
- 阅读源码确认主类 `com.shxyke.MaaTouch.App`：从 **STDIN** 读指令（InputThread），握手输出到 **STDOUT**；未内置 socket server。因此天然以持久子进程 stdin/stdout 通信，无需 localabstract socket、无需 `adb forward`、不占本地端口。

**Alternatives considered**：
- 自行 NDK 编译 openstf/minitouch：重、不可复现、跨 ABI 负担。
- 设备端套 socket + forward：MaaTouch 无内置 server，额外封装复杂、引入端口占用与单例冲突。
- 持久 shell stdin（早期曾顾虑其缓冲/断管）：配合独立 stdout 读线程、写入前进程存活检测、写入中途失败的不确定语义与看门狗重连，可靠性与 socket 等价且更简单，故采纳。

## 决策 2：触控协议与握手（真机实测）

启动命令（作为 `adb shell` 的单个参数）：

```text
CLASSPATH=/data/local/tmp/maatouch app_process / com.shxyke.MaaTouch.App
```

真机（720×1280，Android 9，x86_64）实测握手输出：

```text
^ 10 720 1280 255
$ 255
```

- `^ <max_contacts> <max_x> <max_y> <max_pressure>`：10 触点、max_x=720、max_y=1280、max_pressure=255。
- `$ 255`：MaaTouch 此处 255 为占位（非 minitouch 的 pid）。
- **无 `v <version>` 行**（与原生 minitouch 不同，解析以 `^`/`$` 为准）。
- max_x/max_y 报告为尺寸量；坐标按 `tx = x * max_x / screen_w` 映射并夹紧到 `[0, max_x-1]`，本机恒等。

指令（兼容 minitouch，扩展 k/t）：

| 指令 | 含义 |
|------|------|
| `c` | 提交批次 |
| `r` | 重置触点 |
| `d id x y pressure` | 按下 |
| `m id x y pressure` | 移动 |
| `u id` | 抬起 |
| `w ms` | 设备端等待（swipe 控节奏用） |
| `k key d/u/o` | 按键（下/起/单次） |
| `t text` | 文本输入 |

tap（单 commit 含 down+up）：

```text
d 0 x y 1
u 0
c
```

swipe（设备端按 w 节奏执行，整批一个 c）：

```text
d 0 x1 y1 1
m 0 xi yi 1
w <step>
...
m 0 x2 y2 1
w <step>
u 0
c
```

pressure 经 Java InputManager 注入仅为元数据，非零（用 1）即可触发。

## 决策 3：部署与生命周期

- **部署**：`adb push assets/runtime/maatouch/maatouch /data/local/tmp/maatouch`；dex 经 CLASSPATH 加载、只需可读，**无需 chmod 可执行权限**。每次 start 推送覆盖。
- **连接**：Popen 持久 `adb shell <启动命令>`，stdin/stdout/stderr 管道；独立守护线程读 stdout（启动取两行握手，之后持续 drain 防管道阻塞）。
- **看门狗**：1s 周期检测子进程退出 → 退避后重新 app_process（不重新 push），重连计数；连续 5 次失败置 fallback（持续 adb）。
- **关闭**：关 stdin → terminate/kill 子进程 → `adb shell pkill -f com.shxyke.MaaTouch.App`。无 forward 资源需释放。

## 决策 4：失败语义（防重复点击）

| 情形 | 检测点 | 异常 | 上层处理 |
|------|--------|------|---------|
| A 成功 | write+flush 完成 | — | 不调 inner |
| B 写入前不可用 | proc 为 None / poll() 非 None | TouchUnavailable | 回退 inner（安全，仅一次） |
| C 写入中途失败 | write/flush 抛 BrokenPipe/ConnectionReset/OSError | TouchInjectionError | 不回退、不重试，上抛由上层/重试策略处置 |

真机脚本验证：fallback 时 inner 恰好收到 1 次 tap；uncertain 时 inner 收到 0 次、异常上抛。

## 决策 5：wait-until 更快响应（US2）

- 默认 poll_interval_seconds 0.5 → 0.2。
- stream：capture() 等待下一帧（毫秒级），节奏 ≈ max(帧间隔, .2)，响应更快。
- on-demand：capture() 为 screencap（~660ms），循环被截图耗时自然拉长，不产生高频截图。
- 已显式指定轮询间隔的节点不受影响。

## 实测数据（真机）

| 指标 | 结果 |
|------|------|
| 握手状态 | healthy，cap=(10,720,1280,255) |
| tap 主机侧耗时 | 0.03 ms |
| swipe 主机侧耗时 | 0.05 ms |
| adb input 地板（对照） | ~90 ms |
| actions 后界面 | 无变化、无弹窗、资源数不变 |
| fallback / uncertain | pass / pass |
