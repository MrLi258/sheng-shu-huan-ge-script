# Tasks: 低延迟执行（Low-Latency Execution）

**Input**: Design documents from `/specs/008-low-latency-execution/`

**Prerequisites**: plan.md、spec.md、research.md、data-model.md、contracts/、quickstart.md

**Tests**: 本项目宪章 IV 强制分层测试，测试任务随实现纳入，采用测试先行。

**Organization**: 任务按用户故事分组，US1、US2 各自可独立实现与验证。

## Format: `[ID] [P?] [Story] Description`

- **[P]**: 可并行（不同文件、不依赖未完成任务）
- **[Story]**: 所属用户故事（US1 / US2）
- 描述含精确文件路径

---

## Phase 1: Setup (Shared Infrastructure)

**Purpose**: 准备触控二进制与配置示例

- [ ] T001 获取 x86_64 触控二进制（openstf/minitouch，备选 MaaTouch），核对 ABI/文件类型，放入 `assets/runtime/minitouch/minitouch`（随包入库；真机握手前不得声称可用）
- [ ] T002 [P] 在 `config/config.example.yaml` 的 device 段补充 `touch_source: "adb"` 与 `touch_assets` 示例

---

## Phase 2: Foundational (Blocking Prerequisites)

**Purpose**: 配置字段与异常基类，US1/US2 共同前提

**⚠️ CRITICAL**: 本阶段完成前不开始用户故事实现

- [ ] T003 在 `src/shengshu_bot/config.py` 的设备配置中新增 `touch_source`（默认 `"adb"`）与 `touch_assets`（默认 `assets/runtime/minitouch`），并从 device 段加载
- [ ] T004 [P] 在 `src/shengshu_bot/touch.py` 定义异常 `TouchUnavailable`（写入前、可回退）与 `TouchInjectionError`（写入中途、不可重试）

**Checkpoint**: 配置与异常就绪，可开始用户故事

---

## Phase 3: User Story 1 - 常驻动作注入 (Priority: P1) 🎯 MVP

**Goal**: tap/swipe 经常驻触控通道 <10ms 下发，异常自动回退 adb，业务与安全门禁零改动

**Independent Test**: 脚本化后端验证三分支真值表；真机完成握手/单点滑动/回退/不确定验证 + 30 分钟长稳

### Tests for User Story 1（先行，先失败）

- [ ] T005 [P] [US1] 新建 `tests/test_touch_backend.py`：指令构建（tap/swipe 逐字节）、坐标映射（恒等/缩放/越界/能力非法）、pressure 取值
- [ ] T006 [P] [US1] 新建 `tests/test_fast_touch_device.py`：A 成功仅一次、B 回退 adb 仅一次、C 上抛且不二次注入；backend=None 与非触控方法委托

### Implementation for User Story 1

- [ ] T007 [US1] 在 `src/shengshu_bot/touch.py` 定义 `TouchCapability` / `TouchHealth` / `TouchStats` 数据类与 `TouchBackend` 协议
- [ ] T008 [US1] 在 `src/shengshu_bot/touch.py` 实现纯函数 `build_tap_commands` / `build_swipe_commands` 与坐标映射（依赖 T007）
- [ ] T009 [US1] 在 `src/shengshu_bot/touch.py` 实现 `MinitouchBackend._deploy`（push/chmod，adb 可脚本化）
- [ ] T010 [US1] 在 `src/shengshu_bot/touch.py` 实现 `_open_connection`（pkill→启动 minitouch -n→adb forward→TCP→读 v/^/$ 握手→解析能力/映射），复用 `frame.StreamFrameSource` 模式
- [ ] T011 [US1] 在 `src/shengshu_bot/touch.py` 实现后台保活线程、看门狗、自动重连、状态迁移与事件上报（touch-source-state/touch-stats）
- [ ] T012 [US1] 在 `src/shengshu_bot/touch.py` 实现 `tap/swipe`（写入前失败→TouchUnavailable，写入中途失败→TouchInjectionError）与 `close`/清理（forward --remove、pkill）
- [ ] T013 [US1] 在 `src/shengshu_bot/device.py` 实现 `FastTouchDevice` 装饰器：三分支真值表、非触控方法委托、`start/close` 生命周期（依赖 T004、T012）
- [ ] T014 [P] [US1] 新建 `scripts/verify_touch.py`，支持 `--stage handshake|actions|fallback|uncertain --json`（依赖 T013）
- [ ] T015 [US1] 接入装配与生命周期：`src/shengshu_bot/cli.py`（统一设备构建函数）、`workbench/daemon.py`、`workbench/runs.py`、`workbench/server.py`（依赖 T013）
- [ ] T016 [US1] 真机验证 quickstart §2–6：ABI 核对、握手、单点/滑动与延迟、回退（B）、不确定（C）
- [ ] T017 [US1] 真机 30 分钟长稳 quickstart §8（`scripts/longrun_stream.py --duration 1800`）

**Checkpoint**: US1 完整可用、可独立演示；默认 `touch_source:"adb"` 时行为与现状一致

---

## Phase 4: User Story 2 - 条件等待更快响应 (Priority: P2)

**Goal**: wait-until 默认轮询 0.5→0.2，条件成立平均尾延迟减半，且不在 on-demand 下诱发高频截图

**Independent Test**: 确定性帧序列测尾延迟；on-demand 下确认条件求值复用缓存

- [ ] T018 [P] [US2] 在 `tests/`（wait-until/executor 相关测试）补充：条件成立时刻→等待结束的尾延迟用例，以及 on-demand 复用缓存、不高频截图的回归用例
- [ ] T019 [US2] 在 `src/shengshu_bot/workflow/descriptors.py` 将 wait-until 的 `poll_interval_seconds` 默认 0.5 改为 0.2
- [ ] T020 [US2] 在 `src/shengshu_bot/workflow/executor.py`（wait-until，约 505–519）确认条件求值走视觉缓存；若 on-demand 无法安全复用，则按帧源模式决定实际间隔（stream=0.2 / on-demand=0.5）
- [ ] T021 [US2] 真机或干跑验证 wait-until 节奏与超时行为不回退

**Checkpoint**: US1、US2 均可独立工作

---

## Phase 5: Polish & Cross-Cutting Concerns

**Purpose**: 文档、全量验证、交接与提交

- [ ] T022 [P] 更新 `docs/performance-tuning.md`（标注 F1/F2 与 US1/US2 落地状态），并在 `docs/` 增补常驻触控/失败语义说明
- [ ] T023 运行 `uv run pytest` 全量全绿（本特性不涉及前端；若触及前端再 `pnpm build`）
- [ ] T024 [P] 在 `docs/handoff/` 写交接，真机验证与长稳状态如实标注（未验证不得声称通过）
- [ ] T025 按 quickstart 全流程复核；分类提交（代码 / 二进制与素材 / 文档分开），只 add 本次文件、不触碰工作区在制品

---

## Dependencies & Execution Order

### Phase Dependencies

- Setup（Phase 1）→ Foundational（Phase 2，BLOCKS 全部 US）
- US1（Phase 3，P1）→ US2（Phase 4，P2），按优先级串行；二者无强功能耦合，理论上 Foundational 后可并行
- Polish（Phase 5）依赖所选 US 全部完成

### User Story Dependencies

- US1：依赖 T003/T004，不依赖其他故事
- US2：依赖 T003；与 US1 独立，可并行，但建议在 US1 真机验证后进行

### Within US1

- 测试 T005/T006 先写并失败 → 数据类/协议 T007 → 纯函数 T008 → 部署 T009/连接 T010/保活 T011/方法 T012 → 装饰器 T013 → 脚本 T014/装配 T015 → 真机 T016/T017

### Parallel Opportunities

- T002 与 T001 并行；T004 与 T003 并行
- T005 与 T006 并行（不同测试文件）
- T014 与 T015 在 T013 完成后可并行（不同文件）
- T018 与 US1 后期可并行准备；T022/T024 与 T023 可部分并行

---

## Implementation Strategy

### MVP First（US1）

1. 完成 Phase 1/2
2. 完成 Phase 3（含真机与 30 分钟长稳）
3. 停下来验证：默认 adb 行为不变、切 minitouch 后动作变快且无回退
4. 真实 config 保持 `touch_source:"adb"`，长稳通过后再切 `"minitouch"` 挂机

### Incremental Delivery

- US1 交付并挂机观察 1–2 天 → 再加 US2
- 每个故事独立可验证、不破坏既有行为；回滚仅需把 `touch_source` 改回 `"adb"`

---

## Notes

- [P] = 不同文件、无依赖；同一文件内的 touch.py 任务串行
- 注入不确定（情形 C）绝不自动重试/回退，是防重复点击的核心
- 真实 config、凭据、运行期产物不入库；只 add 本次文件
