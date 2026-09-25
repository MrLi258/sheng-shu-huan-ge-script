# 交接：高性能方案降级策略开关（minicap / MaaTouch）

- 日期：2026-09-25
- 操作者：doubao
- 分支：feat/fallback-policy-switch
- 对应 spec：spec 008（低延迟执行）后续增强

## 本次目标

minicap 帧流 + MaaTouch 触控（高效模式）与降级后的 ADB screencap + `adb input`（降级模式）下，同一套工作流可能跑出不同结果：新技术能成功、降级后可能失败。原框架在高性能方案不可用时会**静默自动降级**，反而成为隐藏隐患。本次在保留降级机制的前提下，新增一个**一键开关**显式选择是否接受降级，并把默认改为**不允许降级**。

## 已完成（基于 main 636e299）

后端：

- `src/shengshu_bot/config.py`：`AppConfig` 新增 `allow_runtime_fallback: bool = False` 与 `config_path: Path | None`；`load_config` 读取 `device.allow_fallback`（缺省 False）并回填配置文件路径。
- `src/shengshu_bot/frame.py`：`build_frame_source` 新增 `allow_fallback=False`；stream/minicap 模式仅在允许时挂 `OnDemandFrameSource` 兜底，否则 `StreamFrameSource._fallback=None`（帧流不可用即抛错）。
- `src/shengshu_bot/device.py`：`FastTouchDevice` 新增 `allow_fallback=False`；`tap/swipe` 捕获 `TouchUnavailable` 时，不允许降级则直接上抛，允许才回退 inner(adb)。`TouchInjectionError`（写入中途不确定）始终上抛、不回退。
- `src/shengshu_bot/cli.py`：`_device` 传入 `allow_fallback`；`_start_touch` 在常驻触控启动失败时，不允许降级则上抛，允许才保持原"WARN + backend=None"。
- `src/shengshu_bot/workbench/daemon.py`、`account_daemon.py`、`runs.py`：各 `build_frame_source` 装配点传入 `allow_fallback=self.config.allow_runtime_fallback`。
- `src/shengshu_bot/workbench/server.py`：`GET /api/v1/environment` 返回 `frame_source` / `touch_source` / `allow_runtime_fallback`；新增 `POST /api/v1/environment/fallback-policy`，校验布尔、写回配置，返回环境快照与 `restart_required: true`。
- `src/shengshu_bot/workbench/config_writer.py`（新建）：`write_fallback_policy` 用 ruamel round-trip 写回 `device.allow_fallback`，保留注释、键序与原换行风格（CRLF/LF）。
- `config/config.example.yaml`：device 段新增 `allow_fallback: false` 及说明，更新帧源/触控注释。

前端：

- `web/src/Modules.tsx`：环境与设备页新增"高性能方案降级策略"勾选框，勾选即写回配置并提示"重启工作台后生效"，同时展示当前帧源/触控；带保存防重入。

测试：

- `tests/test_fallback_policy.py`（新建）：帧源有无兜底、触控不允许降级直接上抛、配置读取 true/false/默认、写回 round-trip 保留注释。
- `tests/test_fast_touch_device.py`：两个"期望回退"的用例显式传 `allow_fallback=True`（默认已改为 False）。

## 追加修复（2026-09-26）：不降级模式冷启动 / 重连误杀

真机重启工作台跑多账号，第一个账号一开始即报"帧流不可用且未配置 screencap 兜底"。

- 根因：`capture()` 对帧流只等 `wait_timeout=0.5s`；而冷启动 `_open_connection` 启动 minicap 后**固定 `wait(2.0)`**、首次还要 push 二进制，必然 >0.5s；RECONNECTING 状态 capture 更不等待、立即抛错。允许降级时 0.5s 后走 screencap 掩盖了它，关闭降级后暴露为**必现误杀**——而此刻 minicap 其实已连上（进程 R、forward、ESTABLISHED 都在）。
- 修复（frame.py）：
  - 不降级模式 capture 改为**有界等待帧流恢复**：新增总预算 `unavailable_timeout`（默认 20s，覆盖冷启动 2-3s + 一次重连 backoff 2+4s），帧到即返回、持续超预算才抛 DeviceError；等待覆盖 STARTING / HEALTHY / RECONNECTING。
  - 允许降级模式行为不变（仍 0.5s 无帧走 screencap）。
  - `_open_connection` 去掉固定 `wait(2.0)`：forward 提前建立，新增 `_connect_with_retry` 轮询连接、minicap 就绪即提前（窗口 2s）。
  - `build_frame_source` 透传 `unavailable_timeout`。
- 新增测试（test_stream_frame_source.py，3 项）：不降级等待预算内延迟帧、预算耗尽才抛错（断言确有等待）、允许降级快速返回不等总预算。

## 追加修复（2026-09-26，提交 4e2b0a4）：中断后复用死帧源

现象：运行过程中报错中断后，再次启动运行连不上帧流；但重启工作台后恢复正常。

- 根因：所有清理/停止路径（runs 普通 run finally、runs lifecycle finally、daemon work finally、account_daemon.stop）都调用 `frame_source.close()`，却**没有把 `context.frame_source` 重置为 None**。下次运行的创建守卫 `if context.frame_source is None` 判定为 False、不重建，复用 state=STOPPED 的死帧源；capture 对 STOPPED 帧源立即走兜底/抛错，表现为"连不上"。重启工作台则 context 重建、frame_source=None、重新 build，故能恢复。
- 修复：四处清理路径在 close 后统一把 `context.frame_source` 置为 None，让下次运行守卫触发全新帧源（close 已彻底释放设备端 minicap 进程 / forward / socket）。
- 新增测试（test_frame_source_lifecycle.py，1 项）：多账号 stop 后断言帧源被 close 且 context.frame_source is None。

## 验证状态

- 后端 pytest：全量通过、无失败（含两次追加修复共新增 4 用例）。
- 前端 vitest：100 passed（23 个测试文件）。
- 前端 build：`pnpm build`（tsc -b && vite build）通过，static 产物已更新。
- 真机验证：**未验证**。降级触发时机（minicap 断线、MaaTouch 注入失败）不可人为控制，无法稳定构造；仅做了只读监控与单元/组件级验证。需在后续自然运行中观察：关闭降级且高性能方案故障时是否如预期直接报错停止、写回并重启后开关状态是否正确。

## 未完成与下一步（按优先级）

1. 真机校验：重启工作台已能正常跑多账号、冷启动不再误杀、中断后重新运行能重连帧源；严格不降级在高效方案真正故障时是否如预期直接报错，需自然触发观察。
2. 校验通过后推送本分支并开 MR；本分支基于旧 main（636e299），推送前需先合入最新 main（已含 MR !3/!4/!5）。
3. `git stash@{0}`（wip-tasks-interrupts-while-validating-fallback）在切回 main 后 `stash pop` 恢复在制品。
4. spec008 工作流侧 L1–L5（见 docs/performance-tuning.md）尚未做。

## 决策记录

- **一个布尔同时管帧源与触控**：呼应用户"一键配置"，避免两个开关组合出歧义状态。
- **默认不允许降级（False）**：用户拍板。高效与降级模式执行结果可能不同，默认严格更安全。
- **重启生效、不做运行时热切换**：热切换需重建帧源/触控装饰链并通知所有子系统，风险高、收益低；用户接受重启。
- **降级机制保留不删**：显式允许时仍可回退，保留弹性。
- **写回用 ruamel round-trip**：保留用户配置文件的注释、键序与 CRLF/LF，不破坏手工配置。
- **TouchInjectionError 不回退**：写入中途失败语义不确定，回退可能造成重复点击，按 spec008 原则一律上抛。

## 给下一个 agent 的注意事项

- 工作区有约 60 个与本功能无关的在制品（assets/interrupts、assets/tasks 新增目录、web/package.json、web/pnpm-lock.yaml、`_diag_*.py`、`_scan*`、`artifacts/`），**严禁提交**；提交时只显式列出本功能文件。
- `git stash@{0}` 是 assets/tasks 的在制品，注意按第 2 步恢复，勿丢失。
- `server.py` 约 1650 行、CRLF，无法安全整读/Edit；改动用临时 Python 脚本二进制读、断言锚点唯一后精确替换。
- 真实 `config/config.yaml`、`logs/.workbench_token`、账号状态文件不入库，勿回显其中凭据。
- 监控在跑设备（emulator-5556）保持只读；真机验收单台串行。
