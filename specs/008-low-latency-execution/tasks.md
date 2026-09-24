# 任务清单：低延迟执行（spec 008）

**Feature**: `008-low-latency-execution`
**Spec**: `spec.md` · **Plan**: `plan.md`

> 实际实现采用 MaaTouch（app_process + stdin/stdout），与早期"minitouch + socket forward"设想不同，详见 plan/research。

## Phase 1：Setup

- [x] T001 获取触控二进制：MaaTouch v1.1.0（经 gh-proxy 下载），落盘 `assets/runtime/maatouch/maatouch`（dex/APK，跨 ABI）

## Phase 2：Foundational（US1 前置）

- [x] T002 实现 `src/shengshu_bot/touch.py`：MaaTouchBackend（Popen app_process、stdin 下发、stdout 握手、看门狗重连）+ 纯函数（parse_greeting/map_coordinates/build_tap_commands/build_swipe_commands）
- [x] T003 `config.py` 增加 touch_source（默认 adb）/touch_assets；`config/config.example.yaml` 增加示例
- [x] T004 `device.py` 增加 FastTouchDevice 装饰器（三分支真值表）
- [x] T005 `tests/test_touch_backend.py`（握手解析/坐标映射/指令构建）
- [x] T006 `tests/test_fast_touch_device.py`（三分支、委托、生命周期）

## Phase 3：US1 常驻动作注入

- [x] T007 `scripts/verify_touch.py handshake`：真机部署+握手 healthy、cap 正确
- [x] T008 `scripts/verify_touch.py actions --yes`：安全点 tap/swipe 主机侧 ≈0.03/0.05ms，截图复核无副作用
- [x] T009 `fallback`：后端写入前不可用 → inner 恰好一次
- [x] T010 `uncertain`：写入中途失败 → 异常上抛、inner 0 次
- [x] T011 看门狗：进程退出自动重连、退避、连续 5 次失败进 fallback（代码实现；真机断线重连由长稳观察）
- [x] T012 `cli.py` 装配 FastTouchDevice + 后端生命周期（start/容错降级/finally close）
- [x] T013 daemon/workbench：复用同一 device，触控在装饰器层对上层透明，无需额外改动
- [ ] T014 真机端到端：启用 touch_source=maatouch 跑任务/挂机 30 分钟，核对无重复点击/漏点（**待用户长稳观察**）

## Phase 4：US2 条件等待更快响应

- [x] T015 `descriptors.py` wait-until poll_interval_seconds 默认 0.5 → 0.2
- [x] T016 执行器轮询安全：核实 _evaluate 每次经 capture() 取新帧（stream 毫秒级、on-demand 截图耗时自然限流），无需额外缓存改造
- [x] T017 现有 wait-until 测试覆盖节奏与超时；默认值变更不破坏显式指定间隔的节点

## Phase 5：Polish

- [x] T018 更新规格文档（plan/research/data-model/contracts/quickstart）对齐 MaaTouch stdin
- [x] T019 全量 `pytest` 全绿（562 项）
- [ ] T020 `docs/handoff/` 写交接（含真机验证状态与长稳待办）
- [ ] T021 分类提交（代码/二进制/测试/文档分开）

## 依赖与顺序

Setup → Foundational（T002–T006）→ US1（T007–T014）→ US2（T015–T017）→ Polish。
T005/T006 与 T004 可并行准备；US2 独立于 US1。

## 验收对应

- US1：T007–T014（真机握手/动作/回退/不确定/长稳）。
- US2：T015–T017（默认轮询 0.2，安全不增截图负担）。
