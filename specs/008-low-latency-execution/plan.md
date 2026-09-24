# Implementation Plan: 低延迟执行（Low-Latency Execution）

**Branch**: `008-low-latency-execution` | **Date**: 2026-09-24 | **Spec**: [spec.md](spec.md)

**Input**: Feature specification from `/specs/008-low-latency-execution/spec.md`

## Summary

在 spec 007 常驻帧流（取帧 659ms → 1.6ms）已合入的基础上，本特性消除单个动作周期中剩余的两类延迟：

1. **常驻动作注入（US1，P1）**：新增一条与帧流对称的常驻触控通道（minitouch），点击/滑动经本地 socket 直接写入设备输入节点（目标 <10ms），替代每次新起 `adb shell input`（~90ms 地板、真机常 100–300ms）。通过一个设备装饰器接入，**任何不可用/未就绪/注入不确定场景都自动回退到原有 adb input**，业务逻辑与安全门禁零改动。
2. **条件等待更快响应（US2，P2）**：wait-until 默认轮询间隔 0.5s → 0.2s，条件成立的平均尾延迟减半；前提（廉价取帧）已由帧流满足。

“缩小搜索区域 / 位置缓存”经核实为伪命题（素材已普遍声明贴合目标的小 region、识别本就 1–2ms），不纳入本期。

## Technical Context

**Language/Version**: Python 3.12（`>=3.12,<3.13`）

**Primary Dependencies**: 标准库 `subprocess`/`socket`/`threading`；OpenCV（既有）；无新增第三方 Python 依赖。设备侧新增一个预编译触控注入二进制（minitouch，x86_64）。

**Storage**: 无数据库；触控二进制随包入库于 `assets/runtime/minitouch/`，运行时 push 到设备 `/data/local/tmp/`。

**Testing**: `uv run pytest`（合成图 + FakeDevice + 脚本化 socket/进程）；真机只读/单点验证 + 30 分钟长稳。

**Target Platform**: Windows + 雷电模拟器（720×1280，Android 9 / SDK28 / x86_64）。

**Project Type**: 本地自动化框架（library + CLI + 本地 FastAPI 工作台）。

**Performance Goals**: 单次 tap/swipe 注入延迟进入 <10ms 量级（现状 ~90ms 起）；wait-until 平均尾延迟降低约一半；动作周期固定开销显著下降。

**Constraints**: 稳定性不下降为硬约束——任务/弹窗成功率不得低于优化前；禁点区与三级授权不被绕过；注入结果不确定时禁止自动重试（防重复点击），按 fail-closed 处理。

**Scale/Scope**: 新增 1 个触控模块（约 1 个源文件 + 1 个设备装饰器）、1 处节点默认值调整、配置项与装配点若干；覆盖现有全部任务与弹窗（业务无感）。

## Constitution Check

*GATE: Must pass before Phase 0 research. Re-check after Phase 1 design.*

依据 `.specify/memory/constitution.md`（v1.1.0 五原则）：

- **原则 I 视觉确认后行动 —— 通过**：本特性只替换“动作如何下发”和“条件多久复查一次”，不替换、不跳过动作前门禁（action_gate）与动作后状态验证；wait-until 仍以视觉条件判定。注入变快后，动作后视觉验证是防止重复/越界的硬保证。
- **原则 II 安全边界不可绕过 —— 通过**：FastTouchDevice 位于设备层，禁点区检查、三级执行授权发生在更上层（executor/library），触控装饰器无法绕过；不引入进程注入/内存读取/协议伪造等能力（minitouch 走 Android 标准 `/dev/input` 触控接口，与系统触摸事件等价）。
- **原则 III 设备与业务逻辑解耦 —— 通过**：新触控能力实现为 `AndroidDevice` 的装饰器 + 独立 `TouchBackend`，业务、工作流、视觉识别均不直接调用子进程；新增后端是“新增设备适配层”，符合原则。
- **原则 IV 分层测试是合并门槛 —— 通过（计划）**：坐标缩放、指令封装、回退切换、不确定注入不重试、轮询间隔等全部用 FakeDevice/脚本化后端做单测；真机按 quickstart 验证并补 30 分钟长稳；修复类改动附带回归测试。
- **原则 V 失败必须可诊断 —— 通过**：通道状态、重连、回退、注入不确定均发可观测事件并写明原因；失败保存现场截图；不吞异常继续执行有副作用的操作。

**结论**：无原则违背，无需 Complexity Tracking 豁免。Phase 1 设计后复核一次（见文末）。

## Project Structure

### Documentation (this feature)

```text
specs/008-low-latency-execution/
├── spec.md              # 功能规格
├── plan.md              # 本文件
├── research.md          # Phase 0：触控注入选型 / 轮询调研
├── data-model.md        # Phase 1：实体、状态、装配
├── quickstart.md        # Phase 1：端到端验证指南
├── contracts/
│   └── touch-channel.md # 触控后端与装饰器接口契约
├── checklists/
│   └── requirements.md  # 规格质量清单
└── tasks.md             # Phase 2：可勾选任务清单
```

### Source Code (repository root)

```text
src/shengshu_bot/
├── device.py                 # 既有：AndroidDevice / AdbDevice / SynchronizedDevice / FakeDevice
│                             #   新增：FastTouchDevice 装饰器（tap/swipe 走触控后端，失败回退内部设备）
├── touch.py                  # 新增：TouchBackend 协议 + MinitouchBackend（部署/连接/保活/重连/指令封装）
├── frame.py                  # 既有：帧源（复用其部署与重连模式，不改语义）
├── config.py                 # 新增：device.touch_source 配置（默认 adb 兜底）
├── cli.py                    # 装配点：_device() 与生命周期
├── workflow/
│   ├── descriptors.py        # wait-until 默认 poll_interval_seconds 0.5 → 0.2
│   └── executor.py           # wait-until 轮询（复用视觉缓存、不打爆 on-demand 截图）
└── workbench/
    ├── daemon.py  runs.py  server.py   # 工作台装配点（同 cli 的设备装饰器）

assets/runtime/
├── minicap/                  # 既有帧流二进制
└── minitouch/                # 新增：minitouch（x86_64）随包入库

tests/
├── test_touch_backend.py     # 新增：指令封装/坐标缩放/部署（脚本化 adb）
├── test_fast_touch_device.py # 新增：回退切换/不确定不重试/其他方法委托
└── （既有 wait-until / executor 测试补充轮询用例）
```

**Structure Decision**: 采用与 StreamFrameSource 完全对称的“常驻后端 + 设备装饰器”结构。触控后端独立于帧源（二者生命周期、连接、回退互不影响）；FastTouchDevice 装饰器是业务与新通道之间的唯一接缝，保证 on-demand/未启用时行为与现状一致。

## Complexity Tracking

> 无宪章违背，无需豁免。

（本特性未引入额外项目/层；FastTouchDevice 是单一装饰器，直接由 AdbDevice 加触控后端即可满足，不需要更复杂的触控抽象层级。）

---

## Post-Design Constitution Re-check

Phase 1（data-model / contracts / quickstart）完成后复核：

- 触控后端仅暴露等价于 `tap/swipe` 的标准触摸能力，未暴露任何绕过安全边界的接口 —— 符合原则 II/III。
- “注入结果不确定 → 不重试、fail-closed；仅在确认未送达时回退 adb”的契约已写入 `contracts/touch-channel.md` —— 符合原则 I/V。
- 全部新增行为均有可脚本化测试与真机验证路径 —— 符合原则 IV。

无新增风险点，准许进入 tasks / implement。
