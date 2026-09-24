# Research: 低延迟执行（Low-Latency Execution）

**Date**: 2026-09-24 | **Spec**: [spec.md](spec.md) | **Plan**: [plan.md](plan.md)

本文件解决 plan 中需要落地的技术决策：① 常驻触控注入的实现与连接方式；② 触控二进制与 ABI；③ 注入失败语义；④ wait-until 轮询调整的前提。

---

## 决策 1：常驻触控注入器 —— 选用 minitouch（socket 模式）

**Decision**: 新增 `MinitouchBackend`，在设备端运行 minitouch，监听 abstract socket，主机经 `adb forward` + TCP 长连接下发触控指令；设备装饰器 `FastTouchDevice` 优先使用它。

**Rationale**:
- minitouch 直接把标准 Linux 触控协议（`/dev/input/eventX` 的 ABS_MT_* 事件）写入输入节点，与真实手指触摸在系统层面等价；单次注入仅一次本地 socket 写，目标 <10ms。
- 协议极简、稳定、长期被 STF / AirTest / 各游戏脚本广泛验证；单点 tap 与分段 swipe 完全覆盖本框架需求。
- 无需 root：shell 用户对 `/dev/input` 触控节点通常具备读写（input 组）；雷电 Android 9 满足。
- socket 模式与 spec 007 的 minicap 帧流**完全对称**，可直接复用其部署、看门狗、重连、forward 清理骨架，降低新代码风险。

**Alternatives considered**:
- **MaaTouch**：minitouch 的现代化改进（更好的 Android 版本兼容、单二进制、同样的 socket 协议）。作为**首选替代**：若 x86_64 minitouch 在雷电上启动/注入异常，则改用 MaaTouch，上层协议与装饰器不变。
- **持久 adb shell + stdin**：`adb shell minitouch` 后向进程 stdin 写命令，省一个 forward；但依赖持久 shell 的 stdin 管道，存在缓冲/断管/退出码不可观测问题，重连与诊断不如 socket 清晰。**不采用**。
- **scrcpy server**：同时做捕获与注入，能力强但部署重、协议复杂，且帧捕获已由 minicap 承担，没必要为注入引入整套 server。**不采用**。
- **sendevent**：每条事件一次 `adb shell sendevent`，一次点击数十次调用，反而更慢且易错。**不采用**。

---

## 决策 2：minitouch 协议与坐标映射

**启动握手**（TCP 连接后 minitouch 先输出）：

```text
v 1
^ <max_contacts> <max_x> <max_y> <max_pressure>
$ <pid>
```

- `v` 协议版本；`^` 设备触控能力；`$` 设备端进程 pid。未收到完整头即视为启动失败。

**指令**（以 `\n` 结束，必须 `c` 提交才生效）：

| 指令 | 含义 |
| --- | --- |
| `d <contact> <x> <y> <pressure>` | 手指按下 |
| `m <contact> <x> <y> <pressure>` | 手指移动 |
| `u <contact>` | 手指抬起 |
| `c [ms]` | 提交（可选等待） |
| `w <ms>` | 等待 |

- **tap**：`d 0 x y P` → `c` → `w <短按时长~40-60ms>` → `u 0` → `c`。保留极短按下时长，避免过快被输入系统判为无效。
- **swipe**：`d` → `c`，按 duration 均匀插值若干 `m` + `w` 分段，最后 `u` → `c`。

**坐标映射**：
- minitouch 的 `max_x/max_y` 是触控面板分辨率，多数情况等于屏幕像素；模拟器可能不同。
- 统一做线性映射：`tx = round(x * max_x / (screen_w - 1))`、`ty = round(y * max_y / (screen_h - 1))`，启动时记录并核对。
- pressure 取非零安全值：`P = max(1, min(50, max_pressure))`。
- **若启动头能力值明显异常（max_x/max_y 为 0 或与屏幕分辨率严重不成比例且映射不可信），不启用触控后端、回退 adb。**

---

## 决策 3：触控二进制与 ABI

- 目标设备 ABI：实施时先 `adb shell getprop ro.product.cpu.abi` 核对（预期 `x86_64`，雷电 Android 9 / SDK28）。
- 二进制来源（二选一，按可获取性与真机验证结果定）：
  1. **openstf/minitouch** 官方发布的预编译 `minitouch`（含 x86_64）；项目虽 archived，二进制在 Android 9 仍可用。
  2. **MaaTouch** 发布的单文件二进制（ABI 覆盖、维护更活跃）。
- 二进制放置于 `assets/runtime/minitouch/minitouch`，**随包入库**（与 minicap 同策略），运行时 push 到 `/data/local/tmp/minitouch` 并 `chmod 777`。
- 入库前必须在真机完成启动握手 + 单点/滑动验证；不可凭来源可信就声称可用。

---

## 决策 4：注入失败语义（防重复点击，最关键安全点）

minitouch **没有逐命令成功回执**，因此严格区分三种结果：

| 情形 | 是否已注入 | 处理 |
| --- | --- | --- |
| A. 连接健康，`write()` 完整返回 | 是（commit 后内核已注入） | 判定成功 |
| B. 未连接 / 重连中 / 启动头校验失败 / 写入**开始前**报错 | 否 | **回退 adb input**，记录一次 fallback |
| C. 写入**中途** BrokenPipe/reset，无法确认是否送达 | 不确定（可能已部分注入） | **不重试、不回退 adb**，抛 `TouchInjectionError`，保存现场、fail-closed |

- 情形 C 若自动回退/重试，可能在同一按钮上产生第二次点击（重复领取/误触）。交给动作后视觉验证：界面没变则由任务既有的、基于视觉的重试/恢复逻辑处理，安全且可诊断。
- 该语义写入 `contracts/touch-channel.md`，并用单测固化（B 必须回退、C 绝不产生第二次注入）。

---

## 决策 5：wait-until 轮询 0.5s → 0.2s

**Decision**: wait-until 节点默认 `poll_interval_seconds` 由 0.5 改为 0.2；条件成立的平均尾延迟由 ~0.25s 降到 ~0.1s。

**Rationale / 前提**:
- stream 帧源下取帧 ~1.6ms，0.2s 轮询无压力、不增加设备负担。
- on-demand 帧源下，必须保证条件求值（`matches(...)`）复用视觉缓存、帧未更新时不重复触发 659ms 截图；实现时核对视觉状态缓存链路，并加测试确认缩短轮询不会在 on-demand 下演变为高频截图。
- 若实测 on-demand 无法安全复用缓存，则该默认值仅在 stream 下生效（on-demand 维持 0.5），由帧源模式决定。

**Alternatives considered**:
- “长短两阶段 sleep”（进入节点先 0.1s 快试 1–2 次再进入正常间隔）：默认 0.2 已足够快，两阶段增加参数与分支、收益边际，**本期不做，列后续**。

---

## 外部对标（印证技术路线）

- **scrcpy**：设备端常驻 server，捕获与注入复用单一 adb 通道，事件延迟约一帧（<16ms）。
- **Appium UiAutomator2**：设备端常驻 bootstrap，命令经 socket 复用，避免反复启动进程。
- **AirTest / Poco**：游戏场景普遍采用 minitouch 类常驻触控注入。

共同结论：**“设备端常驻进程 + 主机 socket 长连接复用 + 失败自动降级”是同类工具兼顾低延迟与稳定的通行架构**；本特性与已合入的常驻帧流一起，把“看”和“点”都迁移到常驻通道，原有 adb 路径永久保留为兜底。

---

## Resolved Unknowns

- 触控注入器：minitouch（socket），MaaTouch 为首选替代 —— 已决。
- 连接/部署/重连：复用 StreamFrameSource 骨架 —— 已决。
- 失败语义：B 回退、C fail-closed 不重试 —— 已决。
- 轮询：默认 0.2，on-demand 以缓存安全为前提 —— 已决。
- 无遗留 NEEDS CLARIFICATION；二进制的实际获取与真机核对作为 tasks 中的显式步骤。
