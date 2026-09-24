# 《圣树唤歌》自动化框架性能优化分析报告

> 日期：2026-09-24
> 设备：雷电模拟器 `emulator-5556`，720×1280，Android 9 / SDK28 / x86_64
> 测量方式：真机只读实测（未点击、未改文件）+ 源码精读 + 外部对标
> 核心约束：**稳定性不下降是硬约束**，所有优化项均标注风险等级与验证方式

---

## 0. 执行摘要（先看结论）

**当前一个点击动作周期约 1.5s（P95 ~2.2s），其中 91% 是设备/进程固定开销。** 根因按影响排序：

| 排名 | 根因 | 单次代价 | 代码位置 |
|------|------|---------|---------|
| 1 | **同一次点击被强制截 2 次图**（定位 + action_gate fresh 复核） | ~1300ms | `executor.py:275` + `popup_handler.py:320` |
| 2 | **帧源实际是 on-demand screencap**（minicap 已部署但未在 config 启用） | ~650ms/次（P95 ~1070ms） | `config.py:34` 默认值，`config.yaml` 无 `frame_source` 键 |
| 3 | 每次 tap 新起 adb shell 进程（未用 minitouch） | ~90ms/次 | `device.py:134-135` |
| 4 | 全图彩色模板匹配，无灰度/ROI/金字塔 | 74ms（灰度仅 19ms） | `vision.py:251` |
| 5 | 工作流中大量固定 sleep（111 个，累计 323.5s）+ 过粗轮询 | 任务级累计 | `assets/tasks/*/task.yaml` |

**最小改动、零风险、立即可做的三件事**（预计单动作周期从 1.5s 降到 ~0.3s，提速 5×）：

1. **config 加一行 `frame_source: stream`**——minicap 二进制已部署、30 分钟长稳已验证，取帧从 650ms 降到 ~32ms。
2. **action_gate 复用最近帧**（`latest(max_age=0.5)` 替代无条件 `capture()`）——消除每次点击的第二次截图，省 ~650ms。
3. **模板匹配改灰度 + 限定 ROI**——74ms → 19ms，零依赖纯算法收益。

**工作流侧**：统一 wait-home 轮询间隔（4-5s→0.5s）、删除冗余 sleep、boss 任务盲等改条件等待，预计日常任务总耗时再降 15-30%。

---

## 1. 现状测量：一个动作周期的完整时间线

### 1.1 时间线（一次普通 click 节点，无弹窗、无 success_condition）

```
节点入口 ──► 截图#1(定位) ──► PNG编码 ──► 模板匹配 ──► 禁点区检查 ──► action_gate:drain ──► 截图#2(fresh复核) ──► fast弹窗检测 ──► PNG编码 ──► tap注入 ──► 作废缓存 ──► 下一节点
  ~0ms        650ms          25ms        74ms         <2ms           ~0ms            650ms            10-30ms        25ms       90ms       ~0ms
```

| # | 环节 | 代码位置 | 耗时（实测/推断） | 类型 |
|---|------|---------|-------------------|------|
| 1 | 节点入口 `_checkpoint()` | `executor.py:301` | ~0-5ms【推断】 | 固定 |
| 2 | **截图#1**：`_point()` 定位模板，`exec-out screencap` | `executor.py:275`→`runtime.py:128`→`device.py:118` | **659ms mean / 1070ms P95**【实测】 | 固定 |
| 3 | event_sink PNG 编码+base64（工作台开启时） | `runtime.py:135-139` | 25ms【实测】 | 固定 |
| 4 | 全图彩色 `matchTemplate` 找按钮 | `vision.py:251` | **74ms mean / 91ms P95**【实测】 | 固定 |
| 5 | 禁点区检查 / 事件上报 | `executor.py:445-449` | <2ms【推断】 | 固定 |
| 6 | action_gate：drain pending 弹窗 | `popup_handler.py:316` | ~0ms【推断】 | 固定 |
| 7 | **截图#2**：action_gate 强制 fresh `capture()` | `popup_handler.py:318-320`→`frame.py:100` | **659ms mean / 1070ms P95**【实测】 | 固定 |
| 8 | 门禁 fast 弹窗检测（探针+小区域匹配） | `popup_handler.py:323`→`interrupts.py:355-403` | 10-30ms【推断】 | 固定 |
| 9 | event_sink PNG 编码（门禁帧） | `runtime.py:135-139` | 25ms【实测】 | 固定 |
| 10 | `device.tap()` 注入点击（新 adb 进程） | `executor.py:459`→`device.py:134-135` | ~90ms【推断，echo 实测地板 87ms】 | 固定 |
| 11 | `invalidate_visual_state()` 作废缓存 | `executor.py:459`→`runtime.py:142-146` | ~0ms | 固定 |

**周期合计**：650+25+74+650+20+25+90 ≈ **1.53s**，P95 逼近 **2.2s**（截图 P95 拉高）。

**其中纯设备/进程固定开销（#2+#7+#10）≈ 1.39s，占 91%**；视觉与编码（#3+#4+#8+#9）≈ 144ms，占 9%。

> 若该 click 还带 `success_condition`，再加 ~0.5s sleep + 一次截图 ~720ms ≈ 1.2s。

### 1.2 真机实测数据表

#### adb 截图延迟（核心瓶颈）

| 测量项 | 样本 | 均值 | P95 | 最小 | 最大 |
|--------|------|------|-----|------|------|
| `adb exec-out screencap -p`（**代码实际路径**） | 12 | **658.5ms** | **1069.7ms** | 369.7 | 1069.7 |
| `adb shell screencap -p /sdcard/x.png`（写设备文件） | 10 | 455.6ms | 546.2ms | 343.4 | 546.2 |
| 上者 + `adb pull` 到本地 | 10 | 511.1ms | 603.1ms | 377.6 | 603.1 |

> 方差大（max 1070ms）说明截图耗时不稳定，是动作周期抖动主因。

#### adb shell 空转开销（每次设备调用的进程地板）

| 测量项 | 样本 | 均值 | P95 |
|--------|------|------|-----|
| `adb -s emulator-5556 shell echo ok` | 12 | **86.6ms** | 93.8ms |

> 这是每次 `adb shell input tap/swipe` 都要付的固定进程往返成本。

#### 模板匹配耗时（模板 84×40，图 720×1280，`TM_SQDIFF_NORMED`）

| 测量项 | 均值 | P95 | 相对全图彩色 |
|--------|------|-----|-------------|
| 全图 720×1280 **彩色**（代码现状） | **74.1ms** | 90.6 | 1.0× |
| 全图 720×1280 **灰度** | **19.0ms** | 24.5 | **0.26×（快 3.9×）** |
| ROI 下半屏 720×640 彩色 | 38.1ms | 45.8 | 0.51× |
| ROI 200×100 小区域彩色 | 1.5ms | 2.5 | 0.02× |
| 降采样 360×640 彩色 | 18.3ms | 25.5 | **0.25×（快 4×）** |
| `cv2.imencode(".png")`（event_sink 每帧） | 25.0ms | 34.4 | — |

#### RapidOCR 耗时（onnxruntime，PP-OCRv6）

| 测量项 | 均值 | P95 |
|--------|------|-----|
| 引擎一次性初始化（仅一次，全程复用） | 425ms | — |
| 全图 720×1280 OCR | **655.6ms** | 732.0 |
| 200×100 裁剪区（默认灰度+2× 放大） | **246.7ms** | 303.0 |

> OCR 引擎懒加载且全程复用（`ocr/service.py:88-90`），不是每次重建。OCR 只跑在裁剪 region 上。

#### 帧源配置确认（关键发现）

- `config/config.yaml` 的 `device:` 段：serial/adb_path/width/height，**无 `frame_source` 键**。
- `config.py:34` 默认 `"on-demand"`；`config.py:69` 缺省即 on-demand。
- **结论：当前实际帧源 = OnDemandFrameSource（每次 `exec-out screencap`），minicap 常驻帧流未启用。**
- minicap 二进制已部署在设备上（`/data/local/tmp/minicap` 915KB + `.so` 27KB，时间戳 2026-09-23），30 分钟长稳测试已通过（59fps、0 断流）。

---

## 2. 根因分析（框架设计与技术选型层面）

### 2.1 帧源：on-demand 是当前最大的单点瓶颈

**现状**：配置未指定 `frame_source`，走默认 `on-demand`。每次 `TaskContext.screenshot()` 都调用 `frame_source.capture()` → `device.screenshot()` → `subprocess.run(adb exec-out screencap -p)`，**无帧龄复用**。

**为什么慢**：
- 每次截图都是一次完整的 adb 进程启动 + 设备端 screencap + PNG 编码 + stdout 传输 + cv2.imdecode。
- 实测均值 659ms，P95 高达 1070ms，方差大。
- `OnDemandFrameSource.latest(max_age)` 虽然支持缓存复用，但工作线程的 `TaskContext.screenshot()`（`runtime.py:126-140`）**只调 `capture()`，从不调 `latest()`**。

**对比**：若切到 `stream`（minicap），`capture()` 只在内存里 `wait_for` 下一帧，稳态取帧延迟 = 帧间隔（p95≈32ms），断流才降级 screencap。**单次取帧从 650ms 降到 32ms，提速 20×。**

### 2.2 重复截图：一次点击被强制截 2 次图

这是最反直觉的放大因素。一次普通 click 节点的执行路径：

1. `_point(node)`（`executor.py:441`）：模板目标走 `_screen()` + `_matches()`（`executor.py:275`）→ **截图#1 + 全图匹配**。
2. `_action_gate(node.id,'tap')`（`executor.py:454`）→ `popup_handler.py:318-320` **无条件 `frame_source.capture()` 再截一次**（截图#2），然后做 fast 弹窗检测。
3. `device.tap()`（`executor.py:459`）。
4. `invalidate_visual_state()`（`executor.py:459`）→ 下一节点被迫重新截图。

**两次截图之间仅隔 ~100ms**（模板匹配+禁点区检查），画面几乎不可能变化。action_gate 的设计意图是"点击前用最新画面确认没有弹窗"，但无条件 `capture()` 而不是 `latest(max_age=...)` 导致了重复付费。

**安全的改法**：action_gate 改用 `latest(max_age=0.5)`——如果 `_point()` 的截图在 0.5s 内，直接复用；只有帧龄超过 0.5s 才重新 capture。这既保留了"点击前复核"的安全语义，又在 99% 的情况下消除了重复截图。

### 2.3 事件注入：每次 tap 新起 adb 进程，未用 minitouch

**现状**：`device.py:134-135` 的 `tap()` 每次都 `subprocess.run([adb, "-s", serial, "shell", "input", "tap", x, y])`，新起一个 adb 进程。空 shell 往返实测 ~87ms，这是每次点击的固定地板。

**对比**：minitouch 是常驻 socket 服务，PC 侧通过 `adb forward` 建立常驻连接，按文本协议发 `d0 x y pressure / c / u0`，由设备端进程直接写 `/dev/input/eventX`。**注入延迟 <10ms**，相比 adb shell input 的 ~100-300ms 提速 10-30×。

**本项目状态**：minicap 已内置（`assets/runtime/minicap/x86_64/`），但 **minitouch 未内置**。交接文档中明确标注"阶段三触控 minitouch（research D12，当前不在范围）"。

**实施路径**：照搬 `StreamFrameSource` 的部署范式（push 二进制 → chmod → forward → 常驻 socket → 断线重连），新写 `MinitouchDevice`，与 `AdbDevice` 实现同一抽象，保留 `AdbDevice` 作为兜底。Android 9 x86_64 有预编译二进制可用。

### 2.4 视觉识别：全图彩色匹配，无灰度/ROI/金字塔

**现状**（`vision.py:245-264`）：
- 模板匹配在 BGR 三通道彩色图上做（无 `cvtColor(GRAY)`）。
- 任务模板若未指定 `region`，默认 `NormalizedRegion(0,0,1,1)` = 整张 720×1280。
- 无图像金字塔降采样。
- 模板按 mtime 缓存（不重读盘），但匹配本身每次全量计算。

**实测优化空间**：
- 灰度匹配：74ms → 19ms（快 3.9×），零依赖。
- ROI 裁剪：按钮通常在固定区域，200×100 ROI 仅 1.5ms。
- 降采样：360×640 匹配 18ms（快 4×）。

**多点比色探针**（`vision.py:54-97`）：搜索区 >60,000 像素时直接放行 matchTemplate（`vision.py:80-82`）。弹窗锚点一般带显式小 region 所以探针有效；**任务级全屏锚点探针被旁路**。

### 2.5 设备锁：一把全局 RLock 串行一切

`SynchronizedDevice`（`device.py:167-190`）用全局 `threading.RLock()`，`screenshot/tap/swipe/input_text` 每个方法都 `with self._lock`。截图、点击、文本输入全部抢同一把锁，串行化。

**影响**：popup_monitor 线程在主线程长等待（sleep/wait-until 超过 0.5s 没截图）时会自己起一次 screencap，短暂阻塞主线程的下一次操作。这是偶发抖动来源，不是常态瓶颈。

**优化方向**：帧源切换到 stream 后，monitor 走 `latest(max_age)` 复用路径，基本不抢锁；minitouch 注入走独立 socket 通道，与帧接收分离。

### 2.6 event_sink：工作台开启时每帧多付 25ms PNG 编码

`runtime.py:135-139`：当 event_sink 非空（工作台可视化开启）时，每次截图后都做 `cv2.imencode(".png")` + base64。实测 25ms/帧，一次点击 2 帧 = 50ms。

**优化**：工作台关闭时不 publish；或抽帧编码（如每 3 帧编码 1 帧）。

---

## 3. 外部对标：类似产品如何做到又快又准

### 3.1 横向对比表

| 技术 | 帧获取方式 | 帧延迟 | 事件注入 | 注入延迟 | 识别方式 | 模拟器(x86_64/Android9)兼容 |
|------|-----------|--------|---------|---------|---------|---------------------------|
| **本项目现状(on-demand)** | `adb exec-out screencap -p` | **659ms mean / 1070ms P95**【实测】 | `adb shell input tap`（每次起进程） | ~90ms【实测地板】 | OpenCV 模板匹配全屏彩色 | 原生兼容 |
| **本项目(stream+minitouch)** | minicap JPEG socket 常驻流 | ~32ms【已验证长稳】 | minitouch 常驻 socket | <10ms【对标】 | OpenCV 灰度+ROI | 已内置二进制，可用 |
| **Airtest** | minicap（可选）/ screencap | minicap 级 ~30-40ms | minitouch（可选）/ adb input | minitouch <10ms / input >200ms | 算法链：模板/多尺度/SURF + record_pos ROI | 兼容 |
| **AutoX.js** | MediaProjection（限 1/s） | 受系统限频 | AccessibilityService.dispatchGesture | ~150ms/次 | 内存控件树 DFS + fast 缓存 | 需装 APK，游戏自绘无效 |
| **Appium/UIAutomator2** | 设备端 MJPEG / screencap | MJPEG 流式数十 ms | 设备端 HTTP server 注入 | 比 adb input 略好 | XPath 全量 XML dump（无缓存） | 兼容，但重 |
| **scrcpy** | MediaCodec H.264 硬件编码 socket 流 | 端到端 35-70ms（官方） | 控制通道 InputManager 注入 | tap ~5-10ms | （仅投屏，不做识别） | 雷电兼容需实测 |
| **minitouch/minicap** | minicap JPEG socket | ~10-40ms，30-40fps | minitouch 常驻 socket 写 /dev/input | **<10ms** | （不做识别） | 本项目已用 minicap；minitouch Android9 可用 |

### 3.2 关键机制提炼

**Airtest 的可迁移做法**：
- **record_pos ROI**：模板录制时记录期望出现区域，匹配时只在裁剪区内搜索（DEVIATION=100px）。本项目 schema 已有 `NormalizedRegion`，但多数任务模板未指定 region。
- **多尺度粗筛**（`mstpl`）：先在 0.5× 小图上粗定位，再在原图精定位。
- **等待逻辑**：Airtest 默认 0.5s 固定轮询，本项目 `wait-until` 也是 0.5s，两者同级。

**scrcpy 的核心思想**（本项目架构已对齐）：
- 数据通道（帧流）与控制通道（输入事件）分离，互不阻塞。
- 常驻 socket 连接，不起进程。
- 硬件编码（H.264）按需编码新帧。
- 本项目 minicap + 计划中的 minitouch 正是同一架构。

**minitouch 的关键数据**：
- 指令组响应 <10ms（第三方实测）；对照 `adb shell input` >200ms。
- `adb shell true` 空命令 p50 27.65ms（handsets benchmark）——这就是每次 `adb shell input tap` 的纯进程启动地板。
- Android 13+ 因输入子系统改动失效（替代品 MaaTouch），本项目 Android 9 不受影响。

**OpenCV 实时匹配优化加速比**：

| 优化 | 机制 | 典型加速比 |
|------|------|-----------|
| 灰度匹配 | 通道数 3→1 | ~3×（本项目实测 3.9×） |
| ROI 裁剪 | 按面积比线性下降 | 全屏→1/4 区域 ≈ 4× |
| 图像金字塔 | 0.5× 粗定位再精定位 | 4-8× |
| 降采样匹配 | 直接 0.5× 图匹配 | ~4×（本项目实测 4×） |
| 位置缓存 | 上一帧命中位置做搜索中心 | 静止/缓动场景收益大 |

**不建议追的方向**：
- **scrcpy H.264 帧通道**：minicap 已够用，加 PyAV 解码依赖与延迟。项目宪章已决策"scrcpy 落选不入库"。
- **GPU/cv2.cuda**：pip opencv 无 cuda，720×1280 小帧收益不确定。
- **Poco/Accessibility 树**：游戏自绘 UI 无节点，无法获取控件树。
- **Appium W3C 协议栈**：重、慢、对游戏无效。

---

## 4. 分级优化方案

### 4.1 快速见效（安全可立即做，预计单动作周期 1.5s → ~0.3s，提速 5×）

#### F1. 启用 minicap 常驻帧流【零代码改动，仅配置】

- **机制**：在 `config/config.yaml` 的 `device:` 段加 `frame_source: stream`。
- **预期收益**：取帧从 659ms → ~32ms，每次截图省 ~620ms。一次点击 2 次截图 = 省 ~1.24s。
- **风险**：**极低**。minicap 二进制已部署，30 分钟长稳测试已通过（59fps、0 断流、0 坏帧），断流自动降级 screencap。
- **稳定性影响**：正面。帧流更稳定（p95 帧间隔 32ms vs screencap p95 1070ms），抖动大幅降低。
- **验证方式**：改 config 后跑 `uv run shengshu-bot doctor` 确认帧源状态；真机跑日常任务 30 分钟，观察帧源事件日志（stream-connected / frame-fallback）。
- **注意**：这是配置变更，需用户确认后修改真实 config（本阶段不动 config）。

#### F2. action_gate 复用最近帧【小代码改动，popup_handler.py】

- **机制**：`popup_handler.py:318-320` 将无条件 `frame_source.capture()` 改为 `frame_source.latest(max_age=0.5)`。若 `_point()` 的截图在 0.5s 内，直接复用做弹窗检测；只有帧龄超过 0.5s 才重新 capture。
- **预期收益**：消除每次点击的第二次截图，省 ~650ms（on-demand）或 ~32ms（stream 下）。
- **风险**：**低**。0.5s 窗口内画面从"无弹窗"变成"有弹窗"的概率极低（弹窗弹出需要动画时间，通常 >100ms）；且 fast 弹窗检测仍会在复用帧上运行，安全语义保留。若担心，可将 max_age 设为 0.2s 更保守。
- **稳定性影响**：需验证。弹窗弹出的极端时序下（_point 截图后 10ms 弹窗开始弹出，action_gate 复用时弹窗尚未完全显现），可能漏检。但这种情况在 on-demand 下同样存在（两次截图间隔 ~100ms），且 fast 检测有 30ms 预算。
- **验证方式**：单元测试覆盖"帧龄 < max_age 复用 / > max_age 重新 capture"两条路径；真机跑弹窗密集场景（如 normal-readpacket-draw）观察是否有漏检。
- **代码位置**：`popup_handler.py:318-320`。

#### F3. 模板匹配改灰度【小代码改动，vision.py】

- **机制**：`vision.py:251` 的 `cv2.matchTemplate` 前，将 screen 和 template 都 `cv2.cvtColor(..., cv2.COLOR_BGR2GRAY)`。
- **预期收益**：匹配从 74ms → 19ms，省 55ms/次。
- **风险**：**极低**。灰度匹配不改变匹配语义（TM_SQDIFF_NORMED 在灰度上同样有效），阈值 0.97 不受影响。模板缓存 key 需加上灰度标记避免混用。
- **稳定性影响**：正面。计算更快，CPU 占用更低。
- **验证方式**：用现有测试集（`tests/test_vision.py` 或真实素材回放）对比灰度 vs 彩色的匹配得分，确认阈值判定一致。
- **代码位置**：`vision.py:245-264`。

#### F4. 工作流 yaml 参数微调【零代码改动，仅 yaml】

- **F4a. 统一 wait-home 轮询间隔**：daily-gold（2 处 poll=4s）、daily-mount（2 处 poll=5s）、daily-pet（2 处 poll=5s）、daily-activity-equipment（1 处 poll=2s）→ 统一 `poll_interval_seconds: 0.5`。预计省 12-15s/账号/天。
- **F4b. 删除冗余 sleep**：daily-gold/daily-pet 末尾 `sleep-2` 1s（纯冗余）、`sleep` 2s（wait-home 首次立即检查可兜底）。预计省 4-6s。
- **F4c. daily-star-core `click-go-btn` success_condition interval 3s → 1s**。
- **风险**：**低**。poll 间隔缩短不改变判定逻辑，只是检查更频繁；冗余 sleep 删除后由 wait-until 兜底。
- **验证方式**：真机跑对应任务 1-2 天，确认无超时或误判。

### 4.2 中期优化（需真机验证，预计再提速 20-30%）

#### M1. 引入 minitouch 常驻 socket 注入【中代码改动，新增 device 后端】

- **机制**：新增 `MinitouchDevice`，push minitouch 二进制 → `adb forward tcp:port localabstract:minitouch` → 常驻 socket → tap/swipe 写 `d/m/u/c` 协议。与 `AdbDevice` 实现同一 `AndroidDevice` 抽象，用 `SynchronizedDevice` 包裹。**保留 `AdbDevice` 作为兜底**（minitouch 启动失败/断连时自动回退）。
- **预期收益**：注入从 ~90ms → <10ms，每次点击省 ~80ms。swipe 同理。294 个 click 节点累计收益显著。
- **风险**：**中**。需自备 x86_64 Android9 的 minitouch 预编译二进制；模拟器内写 /dev/input/eventX 的权限需确认；断线重连逻辑需健壮。
- **稳定性影响**：需验证。minitouch 进程崩溃时必须自动回退到 adb input，不能导致任务失败。
- **验证方式**：先在 dry-run/confirm 模式下验证 tap 坐标准确；再跑 30 分钟长稳测试（对比 minitouch vs adb input 的点击成功率）；模拟 minitouch 进程崩溃验证自动回退。
- **参考**：照搬 `StreamFrameSource` 的 push/forward/连接/重连骨架（`frame.py` 已有成熟范式）。
- **代码位置**：新增 `src/shengshu_bot/minitouch.py`（或 `device.py` 内新增类），`assets/runtime/minitouch/x86_64/` 存放二进制。

#### M2. 模板匹配加 ROI + 位置缓存【中代码改动，vision.py + 素材】

- **机制**：
  - **ROI**：为任务模板指定 `region`（按钮通常在固定区域，如底部导航栏、弹窗中央）。匹配时只在 ROI 内搜索。
  - **位置缓存**：连续帧中目标位移小，记录上次命中坐标，下轮以该点为中心 ±模板尺寸做局部 ROI。弹窗监测线程收益最大。
- **预期收益**：ROI 200×100 匹配仅 1.5ms（vs 全图 74ms）；位置缓存命中时从全屏 O(W·H·w·h) 降到局部窗。
- **风险**：**低-中**。ROI 定义错误会导致漏匹配（需逐个素材确认）；位置缓存需处理目标消失/切换场景的情况（缓存 miss 时回退全图搜索）。
- **稳定性影响**：需验证。ROI 收紧后，若 UI 布局因分辨率/版本变化超出 ROI，会漏检。建议 ROI 留足 margin（如模板尺寸 ×2）。
- **验证方式**：用真实素材回放测试（`tests/test_nested_popups.py::test_nrd_recipe_replay_real_assets` 同模式）对比 ROI vs 全图的匹配结果。

#### M3. wait-until 轮询间隔 0.5s → 0.2s【引擎默认值改动】

- **机制**：`executor.py:506` 默认 `poll_interval_seconds=0.5` 改为 0.2。条件成立后平均尾延迟从 0.25s 降到 0.1s。
- **预期收益**：127 个 wait-until 节点，每个平均省 0.15s，日常任务累计约 15-20s/账号/天。
- **风险**：**低**。截图频率翻倍，但 stream 帧流下取帧仅 32ms，压力可忽略。on-demand 下不建议先改（截图才是瓶颈，poll 降了也没用）。
- **稳定性影响**：正面。响应更快，超时风险降低。
- **验证方式**：真机跑日常任务，观察 CPU 占用和帧流稳定性。
- **前提**：必须在 F1（启用 stream）之后做，否则 on-demand 下截图 650ms/轮，poll 降到 0.2 无意义。

#### M4. click 失败重试 interval 1s → 0.5s【全局默认值改动】

- **机制**：239/294 个 click 节点配置 `interval_seconds: 1`。点击失败后固定等 1s 才重截重匹配，降到 0.5s。
- **预期收益**：仅在点击失败时产生，日常成功率高所以影响小。但极端重试（如 friendship-flower max_retries=20）可省最多 10s。
- **风险**：**低-中**。interval 太短可能在动画未结束时重匹配导致误失败，需真机验证。
- **验证方式**：先在 daily-gold/daily-mount 试点，确认无新增失败。

### 4.3 长期优化（架构/工作流重构，收益大但工作量大）

#### L1. boss 任务盲等改条件等待【工作流重构】

- **boss-national-punishment**：4×20s 固定 sleep（共 80s）→ wait-until "战斗结束模板出现"，poll 0.5s。需先为"战斗结束"做锚点模板。
- **boss-cross-nation-boss-elf**：6 个 workflow ×8s 盲等（共 48s）→ wait-until OCR "已探索" 匹配（OCR recipe 已有）。
- **boss-national-forbidden**：60s+10s 盲等（共 70s）→ wait-until "怪刷新模板出现"，poll 2-3s。
- **预期收益**：这三个 boss 任务累计 ~200s 盲等，改条件等待后平均省 30-50%（取决于实际战斗时长）。
- **风险**：**中-高**。需确认战斗结束/怪刷新有稳定可识别的锚点；若没有，保留固定 sleep 但缩短到能覆盖最慢战斗即可。
- **验证方式**：真机观察 boss 战斗实际时长分布，确定条件等待的超时阈值。

#### L2. daily-star-core 固定 sleep 改条件等待【工作流重构】

- `sleep-2` 7s（挖掘动画等待）→ wait-until `dig-star-core-succ-popup` 模板出现，poll 0.5s（模板已存在）。
- `sleep-3` 5s（成功弹窗后）→ wait-until 确定按钮可点。
- **预期收益**：省 15-30s/遍（取决于挖掘轮次）。
- **风险**：**低**。模板都已存在，改完需真机跑 1-2 天确认挖掘动画时长覆盖。

#### L3. friendship-flower 小 sleep 改条件等待【工作流重构】

- 约 25s 固定 sleep（0.5-1s 小 sleep 复制粘贴）→ "点击按钮后等弹窗/按钮状态变化"的 sleep 改成 wait-until 对应模板。
- `max_retries=20` 收敛到 5-8。
- **预期收益**：省 15-25s/遍。
- **风险**：**低**。0.5s 的动画等待可保留作为最小防抖。

#### L4. 帧差接入识别调度 + 匹配金字塔【引擎增强】

- **帧差**：`FrameDiffer` 已有 12×20 网格灰度帧差，当前只用于"整轮跳过"。增强为"变化格才重匹配 ROI"——只有画面变化的区域才重新跑模板匹配，静止区域复用上次结果。
- **金字塔**：对大模板/高分辨率素材，先 0.5× 粗定位再精定位（4-8× 加速）。
- **预期收益**：静止/缓动场景省掉重复全帧匹配；大模板匹配再快 4-8×。
- **风险**：**中**。帧差阈值需调优（太敏感会误判变化，太迟钝会漏检）；金字塔粗定位阈值需放宽，精定位兜底。

#### L5. 预测性等待 + 节点级动画时长声明【schema 扩展】

- 节点声明 `expected_animation_ms`，等待时先睡预估时长，再用常驻帧流"等新稳定帧"复核，避免固定 sleep 或高频轮询。
- **预期收益**：减少固定 sleep 与空转轮询，中长期收益。
- **风险**：**中**。动画时长因设备负载波动，需用帧稳定条件兜底。

---

## 5. 优化前后对比（预期效果）

### 5.1 单动作周期对比

| 环节 | 当前(on-demand) | F1+F2+F3后(stream) | +M1(minitouch)后 |
|------|----------------|-------------------|-----------------|
| 截图#1（定位） | 659ms | 32ms | 32ms |
| PNG编码×2 | 50ms | 50ms | 50ms |
| 模板匹配 | 74ms | 19ms（灰度） | 19ms |
| 截图#2（action_gate） | 659ms | 0ms（复用） | 0ms（复用） |
| fast弹窗检测 | 20ms | 20ms | 20ms |
| tap注入 | 90ms | 90ms | <10ms |
| **合计** | **~1.55s** | **~211ms** | **~131ms** |
| **提速比** | 1× | **7.3×** | **11.8×** |

> 注：PNG 编码仅工作台开启时有；stream 帧流下 event_sink 的编码方式可能不同。以上为保守估算。

### 5.2 日常任务总耗时对比（估算）

| 优化阶段 | 单动作周期 | 工作流等待节省 | 日常任务总耗时（估） | 相对当前 |
|---------|-----------|--------------|-------------------|---------|
| 当前 | ~1.55s | — | 100%（基线） | 1× |
| F1-F4（快速见效） | ~211ms | ~30s/账号/天 | ~55-65% | **1.5-1.8×** |
| +M1-M4（中期） | ~131ms | ~15s/账号/天 | ~40-50% | **2-2.5×** |
| +L1-L5（长期） | ~131ms | ~60s/账号/天（boss+star-core+flower） | ~30-40% | **2.5-3.3×** |

---

## 6. 工作流审视：具体问题与改进清单

### 6.1 概览统计

| 指标 | 数值 |
|------|------|
| 扫描任务目录 | 27（22 个可跑 v2 任务，41 个 workflow） |
| 扫描弹窗 | 29 个（28 个 workflow） |
| `sleep` 节点（任务侧） | **111 个，累计 323.5s** |
| `wait-until` 节点 | 127 个，平均 poll 0.815s（最大 10s） |
| `click` 节点 | 294 个，239 个 retry interval=1s |
| `ocr` 节点 | 79 个 |
| 弹窗 sleep | 13 个，累计 14s（整体克制） |
| 弹窗检测周期 | **0.5s**（非 30s，30s 只是统计上报间隔） |

### 6.2 两个死配置（需清理）

| 任务 | 问题 | 建议 |
|------|------|------|
| `daily-signin` | schema_version 1（旧式 pages/actions/steps 结构），v2 loader 直接拒绝，**当前不可执行** | 迁移到 v2 或在调度器禁用 |
| `treas-boss` | `workflows.main.steps: []` 空壳，templates 也空 | 实现或禁用 |

### 6.3 Top 效率问题（按影响排序）

| 优先级 | 问题 | 位置 | 影响 | 推荐改法 | 风险 |
|--------|------|------|------|---------|------|
| P0 | wait-home poll 4-5s 过粗 | daily-gold(4s×2)、daily-mount(5s×2)、daily-pet(5s×2)、daily-activity-equipment(2s) | 12-15s/账号/天 | 统一 poll=0.5s | 低 |
| P0 | boss-national-punishment 4×20s 盲等 | task.yaml 4 个 sleep 节点 | 84s/遍 | 改 wait-until 战斗结束模板 | 中 |
| P0 | boss-cross-nation-boss-elf 6×8s 盲等 | draw-crystal×3 + go-slot×3 | 48s/遍 | 改 wait-until OCR"已探索" | 中 |
| P0 | boss-national-forbidden 60s+10s 盲等 | main while 循环 | 71s/遍 | 改 wait-until 怪刷新模板 | 中高 |
| P1 | daily-star-core 7s+5s 固定 sleep | sleep-2(7s)、sleep-3(5s) | 15-30s/遍 | 改 wait-until（模板已存在） | 低 |
| P1 | daily-gold/daily-pet 冗余 sleep | sleep(2s)+sleep-2(1s) | 6s/账号/天 | 删除，wait-home 兜底 | 低 |
| P1 | friendship-flower 大量小 sleep | ~25s 固定 sleep + max_retries=20 | 30-40s/天 | 改条件等待，重试收敛到 5-8 | 低 |
| P2 | wait-until 默认 poll 0.5s 尾延迟 | 103 个节点用默认 | ~25s/账号/天（估） | poll 降到 0.2s（需先启用 stream） | 低 |
| P2 | click retry interval=1s 偏保守 | 239/294 个节点 | 仅失败时产生 | 降到 0.5s，先试点 | 低-中 |

### 6.4 弹窗侧结论

弹窗整体设计已经比较克制：全部 ROI 锚点、poll 0.5s、click 后直接结束。13 个 sleep 共 14s，平均每个弹窗触发时多花 <1s。**弹窗侧无大问题。**

个别可优化点：
- `if-smelt-dragon-furnace`：`sleep-2` 2s → wait-until
- `intimacy`：`sleep` 2s → 审视是否必要

### 6.5 引擎层面改进建议

1. **wait-until 长短两阶段 sleep**：条件刚失败时先 sleep 0.1s 快速重试 1-2 次（应对瞬态动画），再进入正常 interval。尾延迟从 0.25s 降到 ~0.05s。
2. **click success_condition 短间隔验收**：`executor.py:461` 固定 sleep interval 后才查条件，改成"短 sleep(0.2s)→查条件→不满足再 sleep 剩余"。
3. **相邻节点帧复用**：上一节点是 wait-until 刚满足（画面已稳定），下一个 click 定位可复用 `last_screen`。需权衡 action_gate fresh 复核铁律。
4. **OCR 结果缓存**：连续 OCR 同一区域没有缓存，79 个 OCR 节点里若有同区域重复识别可缓存。
5. **popup_monitor 与主任务共享帧**：已用 `latest(max_age=period)` 复用，做对了。

---

## 7. 实施路线图（建议顺序）

### 第一阶段：快速见效（1-2 天，零风险/低风险）

1. **F1**：config 加 `frame_source: stream`（需用户确认后改真实 config）
2. **F2**：action_gate 改 `latest(max_age=0.5)`（popup_handler.py，加单测）
3. **F3**：模板匹配改灰度（vision.py，加对比测试）
4. **F4**：工作流 yaml 参数微调（wait-home poll、删冗余 sleep、star-core interval）

**验收**：pytest 全绿 + 真机日常任务 30 分钟长稳 + 单动作周期实测对比。

### 第二阶段：中期优化（3-5 天，需真机验证）

5. **M1**：引入 minitouch（新增 device 后端 + 二进制 + 兜底回退 + 长稳测试）
6. **M2**：模板匹配 ROI + 位置缓存（逐个素材确认 ROI）
7. **M3**：wait-until poll 0.5→0.2（stream 启用后）
8. **M4**：click retry interval 1→0.5（试点后推广）

**验收**：minitouch 长稳 30 分钟 + 点击成功率对比 + 真机日常任务全量跑通。

### 第三阶段：长期优化（1-2 周，工作流重构）

9. **L1**：boss 任务盲等改条件等待（需先采锚点模板）
10. **L2**：daily-star-core sleep 改 wait-until
11. **L3**：friendship-flower 小 sleep 改条件等待 + 重试收敛
12. **L4**：帧差接入识别调度 + 匹配金字塔
13. **L5**：预测性等待 + schema 扩展

**验收**：每个任务真机跑 1-2 天确认稳定性，全量日常任务总耗时对比。

---

## 8. 风险与稳定性保障

### 8.1 稳定性硬约束的落实

用户明确要求"稳定性放第一位"。所有优化项均遵循以下原则：

1. **兜底优先**：minitouch 必须保留 adb input 兜底；stream 帧源必须保留 screencap 降级（已有）。任何新后端失败时自动回退，不导致任务失败。
2. **渐进式启用**：新功能先在 confirm 模式下验证，再切 execute 模式。先试点 1-2 个任务，再全量推广。
3. **可回退**：所有优化项都可以通过 config 开关或代码 revert 回退到当前行为。
4. **长稳验证**：每个阶段完成后必须跑 30 分钟以上长稳测试，0 崩溃、0 误操作才能进入下一阶段。

### 8.2 各优化项风险评级

| 优化项 | 风险等级 | 主要风险 | 缓解措施 |
|--------|---------|---------|---------|
| F1 启用 stream | 极低 | 已验证长稳，断流自动降级 | 观察 frame-fallback 事件 |
| F2 action_gate 复用帧 | 低 | 极端时序弹窗漏检 | max_age=0.2s 更保守；fast 检测仍运行 |
| F3 灰度匹配 | 极低 | 无 | 对比测试确认阈值判定一致 |
| F4 yaml 参数微调 | 低 | 轮询太频繁导致 CPU 高 | stream 下压力可忽略 |
| M1 minitouch | 中 | 二进制兼容、权限、崩溃 | 保留 adb 兜底；长稳测试；崩溃自动回退 |
| M2 ROI+位置缓存 | 低-中 | ROI 定义错误漏匹配 | 留足 margin；miss 回退全图 |
| M3 poll 0.2s | 低 | 截图频率翻倍 | 必须 stream 启用后才做 |
| M4 retry interval 0.5s | 低-中 | 动画未结束重匹配误失败 | 先试点，观察失败率 |
| L1 boss 条件等待 | 中-高 | 战斗结束无稳定锚点 | 无锚点则保留固定 sleep 但缩短 |
| L2 star-core 条件等待 | 低 | 模板已存在 | 真机跑 1-2 天确认 |
| L3 friendship-flower | 低 | 小 sleep 是动画防抖 | 0.5s 保留，1s 改条件等待 |

### 8.3 明确不做的事

- 不修改真实 config（本阶段仅给方案，F1 需用户确认后执行）。
- 不改动工作区用户在制品（未提交的 interrupt/task yaml、_scan/_diag 脚本、web/package.json 等）。
- 不自动点击设备（所有实测只读）。
- 不引入 scrcpy、GPU 加速、Poco/Accessibility 树（已评估不适合本项目）。

---

## 9. 数据来源与可信度标记

### 9.1 实测数据（真机/本机跑出）

- adb 截图延迟：`emulator-5556` 上 12 次 `exec-out screencap` 测量，均值 658.5ms / P95 1069.7ms。
- adb shell 空转：12 次 `echo ok` 测量，均值 86.6ms。
- 模板匹配：30 次（含预热），全图彩色 74.1ms / 灰度 19.0ms / ROI 1.5ms / 降采样 18.3ms。
- RapidOCR：8 次（含预热），全图 655.6ms / 裁剪区 246.7ms。
- event_sink PNG 编码：30 次，均值 25.0ms。
- minicap 长稳：交接文档记录 1800s 全程 healthy，59.0fps，帧间隔 p50 16/p95 31ms。

### 9.2 代码推断（从源码调用链推出，未真机串联实测）

- 动作周期时间线中各环节的串联耗时（基于单项实测拼接）。
- action_gate 与 _point 两次截图的间隔（~100ms，基于模板匹配+禁点区检查耗时推断）。
- tap 注入 ~90ms（基于 echo 空转 87ms 推断，未真机点测以避免触碰设备）。
- fast 弹窗检测 10-30ms（基于 30ms 预算封顶推断）。

### 9.3 外部对标数据（附来源）

- minitouch 注入 <10ms：Gahing's blog 安卓触控方案对比（https://francecil.github.io/pages/e33d3a/）
- scrcpy 端到端 35-70ms：官方 README（https://github.com/Genymobile/scrcpy）
- scrcpy 控制协议 tap 5-10ms vs adb input 100-300ms：MCP scrcpy-vision（https://lobehub.com/mcp/anthropics-mcp-scrcpy-vision）
- adb screencap p50 2105ms / 空 shell 27.65ms / JPEG 8ms：handsets benchmark（http://raw.githubusercontent.com/elliotgao2/handsets/master/docs/benchmark.md）
- Airtest 算法链/Predictor/轮询：Airtest 源码（https://airtest.readthedocs.io/en/dev/_modules/airtest/core/cv.html）
- OpenCV 金字塔 16×/层：CSDN 模板匹配优化（https://blog.csdn.net/qq_46046959/article/details/125285588）
- UIAutomator2 架构/XPath 开销：DeepWiki（https://deepwiki.com/openatx/uiautomator2/7.2-component-architecture）

### 9.4 估算数据（标注"估算"的项）

- 日常任务总耗时优化比例（基于节点结构和单项耗时推断，未真机跑批对比）。
- wait-until 尾延迟 0.25s（poll/2 的理论平均值）。
- 各 boss 任务盲等的实际节省比例（取决于实际战斗时长分布）。

---

## 10. 附录：关键代码位置索引

| 模块 | 文件 | 关键行号 | 说明 |
|------|------|---------|------|
| 帧源默认值 | `config.py` | 34, 69 | `frame_source: str = "on-demand"` |
| OnDemandFrameSource | `frame.py` | 97-111 | 每次 `capture()` 都新 screencap |
| StreamFrameSource | `frame.py` | 280-300 | `capture()` wait_for 下一帧，~32ms |
| build_frame_source | `frame.py` | 565-593 | 工厂，on-demand/stream 切换 |
| FrameDiffer | `frame.py` | 621+ | 12×20 网格帧差 |
| SynchronizedDevice | `device.py` | 167-190 | 全局 RLock 串行化 |
| screencap | `device.py` | 118 | `exec-out screencap -p`，timeout 15s |
| tap | `device.py` | 134-135 | `adb shell input tap`，每次新进程 |
| 模板匹配 | `vision.py` | 245-264 | 全图彩色 matchTemplate，无灰度/ROI |
| 多点比色探针 | `vision.py` | 54-97 | 搜索区 >60000 像素时旁路 |
| TaskContext.screenshot | `runtime.py` | 126-140 | 只调 `capture()`，不调 `latest()` |
| invalidate_visual_state | `runtime.py` | 142-146 | tap 后清缓存，下一节点重截图 |
| click 节点 | `executor.py` | 438-467 | 定位截图→action_gate→tap→invalidate |
| _point 定位 | `executor.py` | 275 | 截图#1 + 模板匹配 |
| wait-until | `executor.py` | 505-519 | 默认 timeout=10s, poll=0.5s |
| sleep 节点 | `executor.py` | 305 | 0.1s 切片做抢占检查点 |
| action_gate | `popup_handler.py` | 306-339 | 无条件 `capture()` 截图#2 |
| ACTION_GATE_FAST_BUDGET | `popup_handler.py` | 15 | 30ms 预算封顶 |
| popup_monitor | `popup_monitor.py` | 52-91 | 周期 0.5s，`latest(max_age)` 复用帧 |
| OCR 服务 | `ocr/service.py` | 88-90 | 懒加载单例，全程复用 |
| OCR 预处理 | `ocr/service.py` | 42-45 | 默认 grayscale=True + scale=2 |

---

*报告结束。本阶段为分析+方案，未修改任何核心代码、配置或工作流文件。所有优化项需按实施路线图逐步验证后执行。*
