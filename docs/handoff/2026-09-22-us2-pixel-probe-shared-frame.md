# 交接：spec 007 US2 近实时发现（多点比色探针 + 共享帧固定节拍）

- 日期：2026-09-22
- 操作者：doubao
- 分支：feat/popup-realtime
- 对应 spec：specs/007-popup-realtime-detection（US2，任务 T016–T022）

## 本次目标

完成 L1 三级路线的 US2「近实时发现」：在 US1 动作前门禁之上，把每帧全量模板匹配的 O(N) 成本用多点比色探针压到毫秒级，并让弹窗监测消费业务线程的共享帧、按固定节拍采样，为 L2（minicap/scrcpy 帧流）预留帧源接口。

## 已完成

- **PixelProbe 多点比色探针**（提交 39a6965，`src/shengshu_bot/vision.py`）
  - `PROBE_DEFAULT_TOLERANCE=18`、`PROBE_MAX_REGION_PIXELS=60_000`；`PixelProbe.points=(dx,dy,bgr,tol)`，`build_pixel_probe` 选四角内缩 2 + 中心 + 与中心灰度差最大点（去重，K≈6），`load_pixel_probe` 读图失败抛 `VisionError`；<3×3 模板退化恒 True。
  - `passes(screen,(x1,y1,x2,y2))`：用 `cv2.calcHist` 一次 C++ 遍历建 32³ 量化直方图，再查每个代表色的容差邻域 bin 是否非零；邻域按容差保守外扩（宁可放行不漏检）。搜索区 >60k 像素直接放行 matchTemplate（大区域颜色杂、粗筛无收益且零漏检）。
- **recognizer 探针门控**（39a6965，`orchestration/interrupts.py`）
  - `PopupDefinition` 派生 `template_probes` / `anchor_regions`（与 anchors 一一对应，加载期预构建，不改 yaml schema，OCR 锚点 probe=None）。
  - detect 模板锚点先探针后 matchTemplate：拒绝则 `probe_rejects+=1`，all 模式短路、any 模式跳过该锚点；无探针的旧定义不门控（向后兼容）。
- **monitor 固定节拍**（39a6965，`orchestration/popup_monitor.py`）：deadline 节拍，本轮检测耗时从等待中扣除，超期背压（周期不再是「检测耗时 + interval」的漂移累加）。
- **stable_hits 数据层核对**（提交 53d9e0d，8 个 interrupt.yaml）：仅对单锚点、threshold≥0.95、局部小区域的弹窗改 1（broadcast/scre-cent/wedding-rp/normal-readpacket/intimacy/title-replace/rank-rush/reward-notice），每个文件注释了依据；其余保持 2。
- **benchmark 骨架**（39a6965，`scripts/benchmark_capture.py`；0e673f7，`benchmark-baseline.md`）：`--channel/--frames/--period/--contention/--detect/--no-ocr/--json`，输出截图 p50/p95/fps、监测取帧延迟与帧源复用率、检测侧模板/OCR/探针拒绝计数；minicap/scrcpy 通道预留。
- 任务勾选 T016–T021（0e673f7）。

## 验证状态

- 后端 pytest：**全量 463 passed**（US1 后基线 453，新增 test_pixel_gate 7 + test_monitor_shared_frame 3），无 warning 断言。
- 前端 build / vitest：本期未改 web/，无需重建 workbench/static。
- 真机验证：**未验证**（用户明确后续统一测试）。SC-002/003/004 的真机 benchmark、quickstart §4 五项场景、6 个 OCR 弹窗采图均未做。
- 合成观测（不计入验收）：22 个模板锚点全量探针单轮约 **1.5ms**（预算 5ms）；FakeDevice 黑帧 fast 通道每轮 matchTemplate 由 **22 次降到 1 次**（probe_rejects≈9.5/轮、ocr_runs=0）；monitor 共享帧三测试连跑 5 次稳定。

## 未完成与下一步（按优先级）

1. **真机 benchmark + 场景验收（用户在场，execute 授权）**：按 quickstart §3/§4 跑静止/动态/竞争三组，回填 `benchmark-baseline.md` 全部「待真机」格与 handoff；这是 T001/T002/T022/T042 的剩余部分。
2. **notice 全屏锚点收紧（真机）**：`assets/interrupts/notice/interrupt.yaml` 锚点无 region（全屏、threshold 0.9），合成测得其全屏 matchTemplate 约 **80ms/轮**，是探针省下 21 次后唯一剩下、且会顶破动作门禁 30ms 预算导致 fail-open 的点。真机确认公告入口位置后补局部 region（已记入 benchmark-baseline §5）。
3. **US3 静止帧差（T023–T028）**：FrameDiffer（12×20 降采样灰度网格、单格差>25 像素占比>2%、全局变化格<3% 判静止、首帧非静止），静止轮整体跳过；6 个 OCR 弹窗的模板锚点截图需真机采集（quickstart §5），缺图前 OCR 二级化无法完成。
4. 其后 US4（PopupHealth/熔断/monitor 不自杀/去 eval，T029–T033）→ US5（StreamFrameSource 预留，T034–T036）→ US6（指标事件，T037–T039）→ Final（T040–T044，含推送建 MR）。

## 决策记录

- 探针实现三易其稿：逐点 int16 比较（全屏 193ms）→ K 点 4D 广播（61ms，中间数组过大）→ **calcHist 3D 直方图（1.5ms，最终采用）**。直方图量化 bin 宽 8、容差 18 对应 ±2~3 bin，邻域保守外扩保证不漏检。
- 探针安全方向是「只拒绝代表色完全缺失的明确不在场」：误放（探针 True）只多跑 matchTemplate，漏判（探针 False）才会漏弹窗，因此所有退化（大图/极小模板/大区域）一律放行。
- 大搜索区（>60k 像素）探针恒 True：全屏/底板锚点颜色几乎必然存在、粗筛无区分度，交给 matchTemplate 既有成本，由 US3 帧差在静止时整体跳过。
- stable_hits 不做自动降级机制，只逐个人工核对；大区域高阈值弹窗（dead-revive/get-flower/if-smelt/smelt-up/wedding-bless/luckystar）保守留 2，真机看误检再定。

## 给下一个 agent 的注意事项

- `PixelProbe.passes` 的 region 是 **(x1,y1,x2,y2)**（与 `NormalizedRegion.pixels()` 一致），不是 (x,y,w,h)，勿再改错（曾因此误拒真实弹窗，被 SC-001 100 组随机测试抓出）。
- recognizer 探针/region 用锚点索引对齐 `definition.anchors`；旧代码直接 `PopupDefinition(...)` 无探针时 probe=None 不门控，新写 stub 仍须让 `detect` 接受 `*,mode=...,frame_revision=...`、stub `vision.match` 带 `screen_revision` 关键字。
- 真机/ADB/工作台端口单例，多工作区并行写代码可以，真机验收必须串行；execute 动作需用户在场授权。
- 已知遗留（非本期，勿擅改）：if-smelt-dragon-furnace close 分支 target 疑似写错；daily-signin 是 schema v1 被加载器拒绝却被 automation/account-plans 引用；旧 PopupHandler 类、popup_monitor `if self.arbiter and not self.observe` 死分支、interrupts.py 重复 `import re`（T031/T040 清理）；test_accounts 有一个随机密文偶发含明文子串的 flaky 断言（建议改解密比对，待用户确认）。
- 分支 feat/popup-realtime 当前**未推送**，MR（T044）留给用户作为集成者合并。
