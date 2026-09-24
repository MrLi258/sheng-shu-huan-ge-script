# Research: 弹窗近实时检测与动作前门禁（阶段一）

**Date**: 2026-09-22 | **Feature**: 007-popup-realtime-detection
**调研基础**: 按键精灵、大漠插件、Auto.js、Poco、Airtest(minicap)、scrcpy、SikuliX、PopSweeper(arXiv:2412.02933)；完整调研记录见 `docs/handoff/2026-09-22-baseline-popup-review-and-realtime-roadmap.md`。

本文每个决策按 **Decision / Rationale / Alternatives** 记录。阶段一只落地 D1~D11；D12/D13 是阶段二/三的预决策，用于约束本期接口形状。

---

## D1. 引入 FrameSource 帧源抽象，阶段一用 OnDemand 实现

**Decision**: 新增 `FrameSource` 协议（`latest(max_age)` / `capture()` / `stats()`）与 `OnDemandFrameSource` 实现（内部调 `AndroidDevice.screenshot()`，缓存最近帧）。工作线程与监测线程都只依赖该协议。

**Rationale**: 现状监测线程 `device.screenshot()` 与工作线程抢同一把 `SynchronizedDevice` RLock，动作密集时监测被饿死。帧源抽象是阶段二常驻帧流的预付成本——没有它，阶段二要同时改监测、context、handler 三处，属于返工。协议只暴露"最新帧 + revision + 时间戳"，与取帧方式解耦，符合宪章原则 III。

**Alternatives**:
- 直接让 monitor 复用 `context.last_screen`：耦合 TaskContext、无法表达帧龄与"超龄自取"，且阶段二重写。
- 阶段一就上帧流：违反渐进原则，引入原生依赖与模拟器兼容风险（见 D12）。

## D2. 共享帧策略：latest(max_age) 复用 + 超龄自取兜底

**Decision**: monitor 每轮调 `frame.latest(max_age=min_poll_interval)`：缓存帧龄 ≤ max_age 直接返回（零设备调用、零锁竞争）；超龄则 capture 新帧。工作线程每次截图都 `capture()` 刷新共享帧。

**Rationale**: 对应按键精灵 KeepCapture/ReleaseCapture 的"一帧多检"范式。工作线程动作密集时，monitor 几乎零成本复用其帧；业务长睡眠（工作线程不截图）时，monitor 超龄自取，满足 FR-004（长等待期间检测不中断）。max_age 取现有最小 poll_interval（0.5s），不引入新配置项。

**Alternatives**:
- monitor 永不自取、完全依赖工作线程帧：长等待/卡死时检测失明，违反 FR-004。
- monitor 每轮强制 capture：等于现状，锁竞争不变。

## D3. 分区降采样灰度帧差作为第一道门控

**Decision**: `FrameDiffer` 保存上一帧降采样灰度图（12×20 网格），输出全局变化比例与每格变化位图。全局变化低于阈值 → 整轮跳过模板/OCR；弹窗锚点 region 覆盖的网格均无变化 → 跳过该弹窗。

**Rationale**: SikuliX 的 observe/onChange 即用帧差事件避免逐帧全量找图。弹窗出现必然伴随局部像素变化；静止画面（主城挂机、剧情静态立绘）下检测成本趋近于零，直接兑现 SC-003（静止 CPU 降 ≥90%）。降采样灰度 + 网格把帧差本身成本压到亚毫秒。
过场动画/加载转圈会持续触发变化 → 安全方向是退化回完整检测（宁可多检不可漏检），不影响正确性。

**Alternatives**:
- 全屏逐像素 diff：成本高且对编码噪声敏感。
- 光流/背景建模：对本场景过重。
- 不做帧差只做像素探针：静止时仍要跑 27 组探针，无法兑现静止零成本目标。

## D4. 像素探针（多点比色）作为模板匹配前的廉价门控

**Decision**: 每个模板锚点在加载期从模板图抽取 5~8 个特征像素（四角内缩 + 中心 + 最高对比点），记录相对坐标、BGR 值与容差；运行时向量化多点比较，全中才进入 `matchTemplate`。

**Rationale**: 按键精灵 FindMultiColor 与大漠找图的核心思路就是"先验几个特征色点、再做昂贵匹配"，单点比较微秒级，比小区域 matchTemplate 便宜 2~3 个数量级。27 弹窗 × 数点的总成本亚毫秒~1ms 级，保证动作前门禁的 30ms 预算。探针从模板自动派生，零新增素材、零人工配置。

**Alternatives**:
- 人工配置比色点：准确但维护成本高，27 弹窗逐个配不现实；自动派生失效时再考虑手工覆盖字段。
- 直接全模板匹配：小区域模板已是毫秒级，但全屏大图模板与 50 弹窗规模下 O(N) 累积明显，且无法给动作门禁提供"廉价全扫"。

## D5. 模板内存缓存，按 mtime 失效

**Decision**: `VisionEngine` 内缓存 `路径 → (mtime, ndarray)`，`match/find_all/best_confidence` 命中缓存则免 `imread`；提供 `invalidate_template_cache()`，工作台热更素材后调用。

**Rationale**: 现状每帧每锚点一次磁盘 PNG 解码，是纯浪费；模板在一次运行内不变。mtime 校验保留热替换能力，不需要重启进程。加载时也可预热（daemon 装配后对 definitions 涉及的模板预读）。

**Alternatives**:
- 启动一次性加载、不做失效：工作台重新采集模板后必须重启，破坏现有热更体验。
- LRU 容量上限：模板总量小（27 弹窗 + 任务模板，数十 MB 内），字典常驻即可，不需要淘汰。

## D6. OCR 二级化：模板粗筛命中后才 OCR（数据层为主）

**Decision**: 利用现有 `anchor_mode='all'` 的首锚不中即 break 语义（interrupts.py:121），给 6 个 OCR 锚点弹窗在 OCR 锚点前增加一个模板锚点（弹窗特有图标/标题/底板角标）。机制层不新增"OCR 前置条件"概念。无现成模板图的弹窗列入真机采集清单。

**Rationale**: RapidOCR 单次百毫秒级，是检测流水线里最贵的环节，而 6 个 OCR 弹窗每帧各跑一次；大漠 FindStrFast 的点阵字库思路本质也是"先粗定位再识字"。复用 all 语义意味着零新机制、零新测试面。OCR 锚点本身仍保留（文字是最终判据，避免图标相似误判）。

**Alternatives**:
- 用 OCR region 的像素探针门控：文字区像素不稳定（抗锯齿/动画），误拒率高。
- 训练点阵字库：工作量大、字体随 UI 变，RapidOCR 已够用，只需减少调用次数。
- 机制层新增 `requires_template_hit` 字段：与 all 模式语义重复。

## D7. 动作前门禁 = drain 队列 + 快速即时检测（不含 OCR）

**Decision**: tap/input/swipe 发出设备调用前统一走 `NestedPopupHandler.action_gate(executor)`：先 `_drain(scan=False)` 清已入队弹窗，再强制当前帧跑一次"帧差+探针+模板"快速检测（跳过 OCR 锚点弹窗），命中即 observe 并入队处理；快速检测 P95 预算 30ms，超预算则只保留 drain、放行并记指标。DRY_RUN 下只扫描记录。

**Rationale**: 这是把问题从"检测必须足够快"转化为"错误动作物理上发不出去"的关键，对应按键精灵串行范式中"每个动作前穿插廉价检测"。即使后台监测完全没跑，门禁的同步检测也拦住盲点；OCR 弹窗排除在门禁外，是因为 OCR 百毫秒级会卡住每个动作，且 OCR 弹窗（满背包/答题）通常不遮挡即将点击的任务按钮，由后台监测处理可接受。
门禁不替代 `_handle` 的 fresh screenshot 复核（那是处理弹窗前的自证），两者保留。

**Alternatives**:
- 门禁跑完整 detect（含 OCR）：动作延迟不可接受。
- 只 drain 队列、不做即时检测：挡不住"monitor 尚未发现"的新弹窗（正是现状痛点）。
- 仅靠提高 monitor 帧率：无法消除"定位→点击"时间窗内新弹出的弹窗，且帧源未换前有上限。

## D8. stable_hits 保持显式配置，本期只调高置信弹窗为 1

**Decision**: 不做"按置信度自动降级 stable_hits"机制；逐个核对弹窗锚点，仅对阈值高（≥0.95）、区域小且稳定的弹窗在 interrupt.yaml 显式设 `stable_hits: 1`（现状已有 could-refound/stamina-draw/usable-items 三个为 1），其余维持 2，真机验证后再调。

**Rationale**: stable_hits 是误报与延迟的权衡开关，自动降级会把误报风险藏进代码；显式配置可评审、可回滚。门禁（D7）上线后，stable_hits 对"防盲点"已非关键路径，保守调整风险更小。

**Alternatives**: 全部改 1（误报风险）；维持现状（延迟翻倍问题仍在，但门禁兜底后影响降低）。

## D9. 单弹窗识别异常隔离 + 健康计数 + 临时熔断

**Decision**: detect 对每个弹窗独立 try/except：失败计入 `PopupHealth`（连续失败数、最近错误、末次时间）并发 `popup-detect-error` 事件，不中断本轮其余弹窗检测、不杀监测线程；连续失败超阈值（默认 5 次）熔断该弹窗 30s，到期自动重试；熔断状态经事件/指标可见。

**Rationale**: 现状 OCR 异常 `raise VisionError` 直接杀死 monitor 并全局阻断自动化——一个坏锚点拖垮全部弹窗检测，违反宪章 V（失败可诊断）且单点故障面过大。隔离后故障弹窗的问题不再连累其他 26 个；熔断避免坏锚点每轮刷异常浪费 CPU/日志。

**Alternatives**:
- 异常后照旧杀死线程：现状，不可接受。
- 静默吞异常：违反宪章 V（不得吞异常后继续副作用操作）；必须计数+事件。

## D10. eval() 替换为白名单布尔求值器

**Decision**: 用一个仅支持 `accepted/matched/and/or/not/括号` 的小表达式函数替换 `eval(condition, {"__builtins__":{}}, values)`（interrupts.py:113），加载期 `load_interrupts` 已有 condition 词法白名单校验，求值器再做运行时保证。

**Rationale**: 即使 `__builtins__` 清空，eval 仍是应消除的攻击面（condition 来自素材 yaml，属于本机数据但纵深防御）；实现仅十几行，行为完全等价。

**Alternatives**: 保留 eval（现状）；引入 ast.literal_eval（不支持布尔表达式）。

## D11. 指标：内存计数 + event_sink 事件，本期不做工作台面板

**Decision**: FrameSource/DetectionStats/门禁各维护内存计数器（截图/复用/耗时分布、门控拒绝、模板数、OCR 次数、熔断数、门禁拦截数），通过现有 event_sink 发周期事件；benchmark 脚本独立输出延迟数据。工作台可视化面板留后续特性。

**Rationale**: SC-002/003/006 的验收需要数据，但数据采集与展示解耦；先保证指标可导出（日志/事件/脚本），面板是纯展示层，不阻塞实时性目标。

**Alternatives**: 本期直接做 React 面板：扩大改动面、拖慢核心修复；只打日志无结构化计数：无法跑 SC 验收统计。

## D12. 阶段二帧流选型：benchmark 实测后定，接口已预付

**Decision**: 阶段二在 minicap（Airtest 封装，原生读 framebuffer + socket，10~30ms/帧、10~40fps，雷电 x86 通常兼容好）与 scrcpy（硬件编码流，30~120fps、端到端 35~70ms，py-scrcpy-client 可参考）之间，用 `scripts/benchmark_capture.py` 在用户雷电实例上实测帧率/延迟/稳定性/部署成本后决定；screencap 永久保留为兜底降级路径。触控通道（minitouch）不在阶段二必做范围。

**Rationale**: 两者都实现为 `StreamFrameSource(latest/capture/stats)`，业务层零改动——这是 D1 接口预付的收益。模拟器兼容性是经验问题不是纸面问题，必须实测；minicap 对 Android 版本/ABI 敏感，scrcpy 依赖编码器但兼容性近年更好。

**Alternatives**:
- 阶段一就绑定其一：违反渐进，且未实测选型是赌博。
- 大漠式图形 hook（BindWindow dx）：Windows 专有、对模拟器进程注入，合规与稳定性风险高。
- 按键手机版纹理拉流：无公开等价实现。

## D13. 阶段三方向：YOLO 与通用结构检测器互斥，uiautomator 为正交支线

**Decision**: 弹窗规模到 50~100 且 O(N) 模板路线确实到瓶颈时再启动；候选为轻量 YOLO 一次前向检出全部弹窗（PopSweeper, arXiv:2412.02933 已验证移动 GUI 阻断弹窗场景），或不依赖弹窗内容的通用结构检测器（半透明遮罩 + 居中底板 + 右上关闭按钮的通用结构）。原生弹窗（充值/权限/webview 公告）另补 uiautomator/无障碍事件通道，与视觉通道互补。

**Rationale**: YOLO 成本与弹窗数无关但需要标注/训练/模型依赖；结构检测器零训练但只回答"有没有弹窗"，分类仍靠模板。二者是检测流水线头部的二选一，阶段一的流水线分级设计（门控→识别）已预留插入点。无障碍事件对游戏 SurfaceView 自渲染无效（Auto.js 实践结论），只对原生控件有效，故为支线；Poco watcher 需游戏方接 SDK，第三方网游不适用。

**Alternatives**: 继续堆模板（O(N) 终局）；只做结构检测不做分类（无法自动处理，只能兜底关闭）。

---

## 阶段一验收需要的实测数据（benchmark_capture.py）

1. 现状基线：连续 100 次 screencap 的 p50/p95/单次耗时分布与估算帧率。
2. 竞争场景：后台线程模拟工作线程动作（持锁 tap 间隔）时，monitor 每轮取帧延迟分布。
3. 改造后：FrameSource 复用率、静止画面单轮检测耗时、动态画面单轮检测耗时（27 弹窗）。
4. 门禁：动作前快速检测 p50/p95；注入弹窗到动作被拦截的端到端延迟。
数据产出后回填 quickstart.md 与 handoff，作为是否启动阶段二（D12）的决策依据。
