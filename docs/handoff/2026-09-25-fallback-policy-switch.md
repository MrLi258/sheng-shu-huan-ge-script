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

## 治本改造（2026-09-26）：帧源设备级常驻单例（推翻 4e2b0a4 的判断）

4e2b0a4 的"close 后置 None"经真机复验**仍未解决**：中断后再运行依旧报"帧流不可用且未配置 screencap 兜底"。深挖后锁定真正根因不在"引用没重置"，而在**帧源被做成 per-run**。

- 真正根因（受控复现 + minicap 自输出 + 常驻验证三组脚本实证）：
  - 旧设计每个 run 结束都 `close()`（杀 minicap server、`forward --remove`、pkill），下个 run 重新 `_pick_free_port` 换随机端口、重新 forward，并在 minicap 启动到 "Server start" 的临界窗口（约 1s，资源紧张时更久）盲目连接。
  - adbd 在 abstract 端未就绪时可能"接受 TCP 后立即关闭"，客户端拿到半连接、随后读 banner recv 空（"minicap 连接中断"）；频繁创建/销毁虚拟显示还会让 SurfaceFlinger 端状态紊乱持续一二十秒；重连 backoff 指数增长到封顶 30s，坏状态自愈极慢。
  - minicap 自身日志显示其初始化全部成功，是**客户端先断开**导致 EPIPE——并非 minicap 崩溃。对照实验：minicap/forward 只建一次、反复"连接→读 banner→收帧→断开"10/10 成功、每轮 0–10ms。
- 改造内容：
  1. **帧源生命周期跟随设备**：frame.py 新增 `get_shared_frame_source` / `close_shared_frame_source`，帧源实例缓存到 device 私有属性；`_context`（cli.py）创建 context 即挂共享帧源，所有 run/账号共享。
  2. **各 manager 删除 per-run 帧源管理**：runs（普通 + lifecycle）、daemon、account_daemon 移除 build_frame_source 块与 finally/stop 里的 close、置 None；run 中断/成功都不动帧源。普通 run 补 `bind_device_events`。
  3. **StreamFrameSource 健壮性增强**：端口构造时固定一次；forward 建立一次、重连复用（仅 close 时 remove）；"启动 server"与"连接 socket"拆开，连接以**读满 banner** 为成功判据、失败只关 socket 短间隔重试；分级重连——连接/banner 瞬时失败不杀 server、快速重试（`_CONNECT_FAST_RETRIES=5`），仅 server 死亡或帧流静默才重启 server，backoff 封顶由 30s 降到 10s。
  4. **关闭时机**：server.py 设备切换（device_apply）关闭旧 device 共享帧源；FastAPI lifespan shutdown 关闭帧源。
  5. 帧源事件可观测：新增设备级 `_DeviceFrameEventSink`，`bind_device_events` 把当前 manager sink 注册到 device，共享帧源 on_event 动态转发给最新 sink（触控/帧源事件统一）。
- 测试更新：test_frame_source_lifecycle.py 重写为"stop 保留共享帧源 + 单例缓存 + close 才清除"（3 项）；test_stream_frame_source.py 的清理用例改为 forward 复用语义。

## 追加修复（2026-09-26）：天罚魔王 OCR 运行 matched=false（根因：JPEG 4:2:0 色度子采样）

现象：天罚魔王 `ocr-punishment-slot0-refresh` 在"模板识别"页测试 matched=true，但工作流运行时其后 regex-3 的 `refresh_time_slot0_matched=false`，if 分支判断错误。表达式语法经核实无误。

- 根因（离线真实失败截图端到端对照 + 真机 JPEG SOF0 解析双重确证；**推翻"minicap 未带 -Q、Q80 量化损失"的初判**）：
  - 真正杀手是 JPEG 的 **4:2:0 色度子采样**（RGB→YCbCr 后 Cb/Cr 通道 2×2 降采样），与量化 Q 无关。它使高饱和橙金倒计时文字像素偏出 OCR 配方窄容差 color_filter（tolerance 22–25），笔画崩解、regex `HH:MM:SS` 失败。
  - 离线对照（真实失败截图）：无损 PNG 前景笔画 6.36%、OCR `7:06` conf 0.9998；cv2 默认 JPEG 即使 Q100（4:2:0）前景仅 1.15%、OCR 空；cv2 JPEG **4:4:4** Q95 即前景 6.17% conf 0.99、Q100 与无损完全一致。
  - 真机 SOF0 解析：minicap 无论 -Q 80/95/100，分量采样恒 Y=0x22、Cb/Cr=0x11（**4:2:0**）；命令行只有 -Q、无采样参数。故单加 -Q 修不了该 OCR。regex 联合重试重取同样 4:2:0 帧也无效。
- 第一阶段（已做、保留）：minicap `-Q` 贯通（config `minicap_jpeg_quality` 默认 100、frame.py 命令加 -Q）；recognize OCR 测试改走共享帧源（"测试即运行"）。-Q 利于模板匹配/一般 OCR，但单独不足以修复 color_filter OCR。
- 治本修复（路径②：颜色敏感 OCR 按需无损。本机无 NDK，"重编译 minicap 强制 4:4:4"当前不可行）：
  - frame.py：帧源新增 `capture_lossless()`；`build_frame_source` 始终为 StreamFrameSource 持有一个 OnDemandFrameSource 作无损用途（独立于受 allow_fallback 控制的自动降级 fallback），无损取帧**不计入** fallback_count/frame-fallback，无通道则 DeviceError（fail-closed）；OnDemand 的 capture_lossless 即 capture。
  - runtime.py：TaskContext 新增 `screenshot_lossless()`，重构 `_capture(lossless)`。
  - executor.py：OCR 节点在 `preprocess.color_filter.enabled` 为真时取无损帧（新增 `_lossless_screen()`），普通 OCR 仍走快速 capture；click 的 OCR 目标复核同样按需无损，避免把"刷新中 matched=true"误判 false 而误点。
  - server.py：recognize ocr-recipe 分支在 color_filter.enabled 时 runtime_screen 走无损（测试与运行一致），返回 capture 来源 upload/lossless/frame-source。
- 测试：test_stream_frame_source +2（无损走专用源不计降级、无通道 fail-closed）；test_schema_v2 +2（color_filter OCR 走 capture_lossless、普通 OCR 走 capture）。全量 pytest 全绿。
- 真机只读：无损 screencap 战斗画面保留橙金像素 6026 个、通道正常（minicap 单次帧战斗中解码失败，其 4:2:0 损失离线已证）。

### 后续进阶（未做）：编译 4:4:4 minicap

若要消除 color_filter OCR 的 screencap 开销、或这类节点增多，可装 Android NDK，改 minicap 源码（`jpeg_set_quality` 后把 `comp_info[*].h/v_samp_factor=1` 强制 4:4:4）ndk-build 重编 x86_64，实现全帧又快又准。当前本机无 NDK/SDK，暂以路径②落地。

## 验证状态

- 后端 pytest：全量通过、无失败（单例化改造后重跑全绿；test_frame_source_lifecycle 3 项、test_stream_frame_source 清理用例已更新）。
- 前端 vitest：100 passed（23 个测试文件）。
- 前端 build：`pnpm build`（tsc -b && vite build）通过，static 产物已更新（单例化主要改后端，未改前端源码）。
- 真机受控验证（emulator-5554，2026-09-26，通过）：
  - A 反复 run 且不关闭帧源：冷启动 738ms（含 1 次临界窗口快速重连、最终成功），后续 7 个 run 全部 4–44ms、reconnects 不增长、帧源只起一次——**中断后再 run 毫秒级复用**。
  - B 主动断开连接：2517ms 自愈到 healthy 并成功（旧版 20s 超时失败、需重启工作台）。
  - C close 后重建：669ms 干净成功。
- 真机自然场景：**待用户复验**。请在正常多账号运行中自然制造"中断后再运行"，确认不再报帧流不可用；严格不降级在高效方案真正故障时直接报错，也需自然触发观察。

## 未完成与下一步（按优先级）

1. 真机自然复验（受控验证已通过）：正常多账号运行中"中断后再运行"是否毫秒级复用、不再报帧流不可用；严格不降级在高效方案真正故障时是否直接报错，需自然触发观察。
2. 天罚 slot 界面自然复验：运行到天罚 slot 列表确认 `refresh_time_slot0_matched` 与测试一致（color_filter OCR 现走无损，应 matched=true）。
3. 校验通过后推送本分支并开 MR；推送前需先合入最新 main（已含 MR !3/!4/!5）。
4. `git stash@{0}`（wip-tasks-interrupts-while-validating-fallback）在切回 main 后 `stash pop` 恢复在制品。
5. 工作流侧 L1–L5（见 docs/performance-tuning.md）尚未做；后续可评估"编译 4:4:4 minicap"进阶（见上文）。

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
