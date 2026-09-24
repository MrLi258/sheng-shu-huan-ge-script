# 交接：局域预期弹窗（expected_popups，任务作用域 scoped popups）

- 日期：2026-09-24
- 操作者：doubao
- 分支：feat/008-low-latency（**不开新 spec**，作为本分支临时修复；用户明确决定）
- 对应 spec：无（机制级临时修复，未来若大改可再走 Spec Kit）
- 状态：**后端 + 前端已完成并提交（`18ac167` / `00f0b5b`），后端 pytest 与前端 vitest/build 全绿；仅剩真机 A-B 同发端到端待用户配合验证**（进度见文末「执行进度」）

---

## 1. 问题描述（用户原话场景）

普通任务执行中有「一键领取奖励」动作，该动作可能同时触发两个弹窗，真实弹出顺序 **A → B**：

- **A**：「恭喜领取」类弹窗，大概率出现、与该普通任务强绑定。用户认为它业务上属于任务的一个步骤，**不应做成全局实时弹窗**（这类弹窗很多，全做成全局会导致 monitor 检测压力过大、检测不及时）。
- **B**：领取无弹窗奖励导致背包满，触发「背包已满」弹窗，是已注册的**全局实时弹窗**。

现状失败链：B 弹出后 monitor 立即在节点 checkpoint 抢占 → 执行 B 工作流（在 A 残留的现场上跑，假设界面干净）→ B 消除、`_verify_closed` 只查 B → checkpoint 路径 `_drain(scanning=False)` **不做终检扫描** → 恢复任务时 A 仍残留 / 现场已错乱 → 任务失败。

### 根因（两个缺口）

1. **知识缺口**：弹窗机制的检测集里没有 A，处理完 B 后看不见栈底压着 A。
2. **语义缺口**：弹窗抢占处理完后只 verify 自己那个弹窗消失，不做「排空到干净（drain to clean）」的终检。

---

## 2. 方案总览（用户已确认）

给弹窗定义增加**作用域维度**，而不是把 A 升级为全局弹窗：

1. task.yaml 新增可选顶层段 **`expected_popups`**：声明任务私有的局域弹窗（识别 anchors + 引用任务内的消除工作流 `dismiss_workflow`）。素材与消除流程仍在任务目录内，业务内聚。
2. 任务开始执行时把这些定义 **push** 进 NestedPopupHandler 与 PopupMonitor 的检测合集；任务结束 **pop**，天然隔离不泄漏。
3. 局域弹窗标记 **passive（被动）**：monitor 周期检测看到它只记录在场，**不入 pending、不抢占仲裁**——正常无 B 时，A 仍由任务工作流自己的节点处理（零打扰、无重复处理）。
4. 弹窗链一旦处理过全局弹窗（B），链结束前进入**终检扫描**：detect 合集（含 passive），若只剩 passive 弹窗则直接调用其 `dismiss_workflow` 排空，clean 后才恢复任务。
5. 顺序保证：B（全局，priority 默认 1000，数值大优先）先处理；A（scoped，priority 默认 100）在 B 关闭露出后才被终检处理。

### 检测压力

任一时刻 monitor 检测集 = 全局弹窗 + **当前任务的 1~3 个**局域弹窗，增量恒定；任务有几十上百个这类弹窗也不增加常驻负担（只在其任务窗口、即唯一可能出现的时间被检测）。

---

## 3. 数据模型（task.yaml 新增段）

```yaml
workflows:
  main:
    steps:
      - id: claim-all                 # 一键领取
        type: click
        target: {template: {template: claim-all-btn}}
      - id: tap-congrats              # 任务节点里「点掉 A」的步骤保留（主路径不变）
        type: click
        target: {template: {template: congrats-confirm}}
  congrats-dismiss:                   # 局域弹窗引用的消除工作流（可复用同一素材）
    steps:
      - id: tap-confirm
        type: click
        target: {template: {template: congrats-confirm}}

expected_popups:
  congrats-draw:                      # key = 弹窗 id，kebab-case，任务内唯一
    name: 恭喜获得                     # 可选，仅展示
    anchors:                          # 第一版仅支持模板锚点（OCR 锚点报错「暂不支持」）
      - file: states/congrats.png     # 相对任务目录
        threshold: 0.9                # 默认 0.9，范围 (0,1]
        region: {x: 80, y: 380, width: 560, height: 320}   # 可省略=全屏
    anchor_mode: all                  # all | any，默认 all
    dismiss_workflow: congrats-dismiss   # 必填，必须存在于本任务 workflows（建议不要指向 main）
    stable_hits: 1                    # 可选，默认 1，范围 1..100
    priority: 100                     # 可选，默认 100（低于全局弹窗默认 1000）
    cooldown_seconds: 1               # 可选，默认 1，>=0
    timeout_seconds: 30               # 可选，默认 30，>0
```

---

## 4. 后端改动清单（按实施顺序）

### 4.1 `orchestration/interrupts.py`
- `PopupDefinition` 末尾增加两字段：`scope: str = 'global'`、`passive: bool = False`。
- 已有可复用函数：`load_pixel_probe`（模板多点比色探针）。

### 4.2 `workflow/models.py`
- `TaskDefinition` 增加：`expected_popups: dict[str, PopupDefinition] = field(default_factory=dict)`。
  （`PopupDefinition` 用 `from ..orchestration.interrupts import PopupDefinition`，注意 TYPE_CHECKING/函数内引用避免循环导入。）

### 4.3 `workflow/loader.py`（`load_raw` 内）
- 位置：**workflows 解析之后、TaskDefinition 构造之前**（要校验 dismiss_workflow 已存在）。
- 解析 `raw.get('expected_popups')`：
  - 必须是映射；key 用 `_ID.fullmatch` 校验 kebab-case；任务内唯一。
  - 每个弹窗：
    - `anchors` 非空；**仅支持模板锚点**（item 含 `ocr` 键 → 报错「局域弹窗暂不支持 OCR 锚点」）。
    - file 相对 `root` 解析、`relative_to(root)` 越界检查、文件存在（`pending_files` 同 templates 逻辑）。
    - threshold (0,1]；region 可选，复用本文件 `region()` 校验。
    - 构造 `TemplateSpec(f'{popup_id}:{index}', file, popup_id, region, threshold)`；
      `template_probes` 用 `load_pixel_probe`（**函数内 import** `..orchestration.interrupts`，避免顶层循环）；
      `anchor_regions` 用 `NormalizedRegion`（同 load_interrupts 的 87-93 行算法）。
    - `anchor_mode` ∈ {all, any}。
    - `dismiss_workflow` 必填、kebab-case、**必须在已解析的 `workflows` 字典中**。
    - stable_hits 默认 1（1..100 整数）；priority 默认 100；cooldown 默认 1（>=0）；timeout 默认 30（>0）。
  - 构造：
    `PopupDefinition(id, priority, task_id, dismiss_workflow, anchors[0], 0.5, stable_hits, cooldown, timeout, 8, 180.0, tuple(anchors), anchor_mode, None /*handler*/, False /*uses_ocr*/, tuple(probes), tuple(regions), False /*stackable*/, scope='task', passive=True)`
- TaskDefinition 构造处传入 `expected_popups`。

### 4.4 `orchestration/popup_handler.py`（NestedPopupHandler）
- 新增 `push_scoped(self, definitions: dict)`：
  - 加锁；任一 key 已在 `self.definitions` → 抛 `WorkflowError('局域弹窗 id 与已有弹窗冲突: ...')`；
  - `self.definitions = {**self.definitions, **definitions}`；
  - 出锁后 `self.on_definitions_applied(dict(self.definitions))`（同步 monitor）。
- 新增 `pop_scoped(self, ids)`：
  - 加锁；仅移除 scope=='task' 且 id ∈ ids 的键；清理这些 id 的 hits/episodes/pending/pending_detected_at，并 `arbiter.complete_id(POPUP, id)`；
  - 出锁后同样触发 `on_definitions_applied`。
- `observe(found, skipped=())`：
  - found 中 `definition.scope=='task'`（passive）的弹窗：hits 照累计（sustain 需要），但**跳过 stable→pending 与 arbiter.submit 整块**（即现有 118-129 行逻辑对 passive 不执行）；未命中清理逻辑照旧。
- `_drain`：
  - 函数开头新增 `chain_handled=False`；
  - 现有 253 行 `if self._handle(...): scanning=True` → 同时置 `chain_handled=True`；
  - 扫描分支（现 261 行 `found=self.recognizer.detect(...)` 之后）改为：
    ```
    passive_items = [(d,m) for d,m in found if getattr(d,'scope','global')=='task']
    active_items  = [(d,m) for d,m in found if getattr(d,'scope','global')!='task']
    self.observe(active_items)                       # 全局弹窗正常入队
    if chain_handled and passive_items and not active_items:
        for d,_m in passive_items:
            self._handle(context, d.id, invoke, chain_started)   # 终检排空 passive
        continue
    if not found:  # clean，现有 popup-scan-clean 事件 + return
    # ready 判定基于 active_items（现有 268-272 行）
    ```
  - 语义：终检时若同时有全局弹窗 C 与 passive A，先让 C 入队下一轮处理；只剩 passive 才排空。

### 4.5 `runtime.py`（TaskContext）
- 增加两个可选回调字段：
  `interrupt_push_scoped: Callable[[dict], None] | None = None`
  `interrupt_pop_scoped: Callable[[list[str]], None] | None = None`

### 4.6 `orchestration/task_runner.py`（TaskRunner._run）
- 主页恢复后（现 57 行 `popup_stage='workflow'` 之后、58 行 `WorkflowExecutor().run` 之前）：
  ```
  pushed: list[str] = []
  if self.context.interrupt_push_scoped and task.expected_popups:
      self.context.interrupt_push_scoped(task.expected_popups)
      pushed = list(task.expected_popups)
  ```
- `finally`（现 79 行）内：`if pushed and self.context.interrupt_pop_scoped: self.context.interrupt_pop_scoped(pushed)`。

### 4.7 `workbench/daemon.py`
- nested 创建（146 行）之后、且 `definitions_applied` 回调机制已具备（156-159 行会同步 `self._monitor.definitions`）：
  ```
  context.interrupt_push_scoped = lambda defs: nested.push_scoped(defs)
  context.interrupt_pop_scoped  = lambda ids: nested.pop_scoped(ids)
  ```

### 4.8 `workbench/runs.py`
- `_with_popup_handler` 增加参数 `scoped: dict | None = None`：
  - monitor 创建（32 行）后补绑：`nested.on_definitions_applied = lambda v: setattr(monitor, 'definitions', v)`；
  - `monitor.start()` 后：若 scoped，`nested.push_scoped(scoped)`，记录 scoped_ids；
  - `finally`：`nested.pop_scoped(scoped_ids)`（再 monitor.stop，顺序无害）。
- 现 43 行单任务调试调用点传 `scoped=task.expected_popups or None`；
- `_run_lifecycle_workflow`（42-43）同样传；
- 265-320 行 debug session 路径（310 行 nested 处）：若该 session 运行具体 task，补同样的 push/pop（实现时读上下文确认 task 可得；不可得则留待后续并在此标注）。

---

## 5. 前端改动清单

### 5.1 新建 `web/src/ExpectedPopupsEditor.tsx`
- 组件自渲染 `<details className="sidebar-section">` 外壳，summary：「局域预期弹窗（N）」+ 说明文字（仅本任务临时检测、不加入全局、链终检自动排空）。
- 自行 `api('/tasks/'+taskId+'/assets')` 取 `images`（过滤 `file` 以 `.history/` 开头的），供 anchor 素材下拉。
- 列表：每个已注册弹窗一张卡片（id · name；anchor file；dismiss_workflow；编辑 / 删除）。
- 编辑表单字段：弹窗 ID（kebab-case 校验）、中文名、anchor 素材下拉 + threshold + region(x/y/w/h，可折叠，留空=全屏)、`dismiss_workflow` 下拉（props.workflowNames，建议标注不要选 main）、高级折叠（stable_hits/priority/cooldown/timeout）。
- 所有写操作通过 props 传入的 App `edit(fn)`（`fn(raw){ raw.expected_popups... }`），随现有 YAML 保存链路落盘，**无需新后端接口**。

### 5.2 `web/src/App.tsx`
- 在左侧「任务设置」section（现 254 行）之后挂载，仅普通任务：
  `{task && documentKind==='task' && <ExpectedPopupsEditor key={task.task_id} taskId={task.task_id} raw={task.raw} workflowNames={workflowNames} edit={edit}/>}`
- 画布不新增节点；工作流导航条（现 251 行）加一个只读徽章「局域弹窗 N」（N = Object.keys(raw.expected_popups||{}).length）。

### 5.3 `web/src/editorModel.ts`
- `validateStructure(raw)` 追加规则（错误字符串前缀 `expected_popups.<id>: `）：
  - expected_popups 非映射 / key 不符合 kebab-case；
  - anchors 非空数组且每项 file 非空；
  - dismiss_workflow 必须存在于 `raw.workflows`。

---

## 6. 测试计划

### 后端（建议新文件 `tests/test_expected_popups.py`）
1. loader：最小合法 raw 成功解析，字段 scope='task'/passive=True/默认值正确。
2. loader 失败用例：坏 key、anchor 文件不存在、dismiss_workflow 缺失/不存在、OCR 锚点被拒、数值越界。
3. handler `observe`：passive 弹窗命中后 pending 为空、arbiter 无请求。
4. **核心回归（A-B）**：monitor 报 B → checkpoint drain 处理 B → chain_handled 终检扫描到 passive A → invoke dismiss_workflow → A 关闭、clean → 恢复任务成功。
5. push/pop：id 冲突报错；on_definitions_applied 被调用且合集含/不含 scoped；pop 后状态清理。
6. 无弹窗链时（chain_handled=False）passive A 不被处理（任务节点主路径）。
7. 终检同时存在全局 C + passive A：C 先处理、A 下一轮处理（顺序）。
8. task_runner：任务边界 push/pop 被调用（可在现有 task_runner 测试文件追加）。

### 前端
- 新建 `web/src/ExpectedPopupsEditor.test.tsx`：注册/编辑/删除、ID 校验提示、dismiss_workflow 下拉内容、素材下拉。
- `editorModel.*.test` 追加 validateStructure 的 expected_popups 用例。

---

## 7. 提交计划（严格只 add 本次文件，绝不碰用户在制品）

1. `docs: 局域预期弹窗方案与执行计划落档`（本文档，**执行前先提交**）。
2. `feat: 局域预期弹窗后端机制（loader/popup_handler/task_runner 装配）` + 后端测试。
3. `feat: 工作台局域弹窗注册 UI` + 前端测试 + `pnpm build` 的 static 产物（铁律：改前端必须重新 build 并提交 workbench/static）。
4. `docs: 更新局域弹窗交接（验证状态与收尾）`（更新本文档执行进度/验证结果）。

验证门槛：后端 `uv run pytest` 全绿；前端 `pnpm build` 通过。
真机：A-B 同发的端到端场景**待真机验证**（未验证前如实标注，不得声称通过）。

---

## 8. 给下一个 agent 的注意事项

- 工作区有大量**用户在制品**（`assets/interrupts`、`assets/tasks` 多个目录、`web/package.json`、`_diag_*`、`_scan.*`、`artifacts/` 等），**严禁 add/改/提交**；每次提交显式列出路径，不用 `git add -A`。
- 弹窗机制铁律不变：monitor 只检测不动作；任何点击前 fresh screenshot 复核；触控在设备装饰器层、勿重复装配。
- scoped 弹窗的 `handler` 字段为 None，运行时经 `library.resolve(definition.task)`（=当前任务）+ `definition.workflow`（=dismiss_workflow）调用；daemon 的 library 含全部任务，runs 路径含当前任务。
- 内部 id 冲突策略：push 时 scoped id 与全局重名即报错让用户改名（不做命名空间隐式处理，避免日志/事件混淆）。
- 终检若发现「有模态挡屏但谁都不认识」：当前版本不盲点（无通用模态探针），保持恢复任务由任务节点/ recovery 处理；未来可加通用模态探针作为安全网。
- 遗留核对（与本需求无关，别忘）：broadcast-popup 16×17 单锚点是否误检；`inventory-space-not-enough-smelt-low-equ` 与 `smelt-low-equip` 替代还是并存。

---

## 9. 执行进度（执行中实时更新；换号接手先读本节）

- [x] 方案落档（本文档）并先提交 docs —— `d98b363`
- [x] 后端：PopupDefinition（scope/passive）/ TaskDefinition（expected_popups）字段
- [x] 后端：loader 解析 expected_popups（仅模板锚点；OCR 锚点暂不支持）
- [x] 后端：popup_handler push_scoped/pop_scoped + active_enabled + passive observe + _drain 终检排空 + action_gate 过滤 passive
- [x] 后端：runtime/task_runner/daemon/runs 装配（context 回调、任务边界 push/pop、monitor enabled 统一 active_enabled）
- [x] 后端：测试 + 全量 pytest —— 新建 `tests/test_expected_popups.py` 14 用例，全量 pytest 全绿（exit 0）
- [x] 前端：ExpectedPopupsEditor + validateStructure + App 挂载 + 工作流导航徽章
- [x] 前端：测试 + pnpm build + static 产物 —— 新建 ExpectedPopupsEditor.test.tsx 6 用例 + editorModel 1 用例（共 11 新用例），全量 vitest **100 全绿（23 文件）**；`pnpm build` 通过（302 模块），static 产物已更新
- [x] 分类提交 —— 后端 `18ac167`（9 文件 +431/-12）；前端 `00f0b5b`（8 文件 +442/-151，含 static 产物）
- [x] 更新本文档验证状态与收尾，docs 提交（本次提交）
- [ ] 真机 A-B 同发验证（**待用户配合，未做；未验证前不声称端到端通过**）

### 验证状态小结（截至本次收尾）
- 后端：`uv run pytest` 全绿（含 14 个新用例，覆盖 loader 校验、passive 不入队不仲裁、A-B 回归 B→A 顺序排空、全局 C 先于 passive A、push/pop 生命周期与冲突、TaskRunner 边界）。
- 前端：全量 `vitest` 100 全绿；`pnpm build`（tsc -b && vite build）通过，workbench/static 已随 `00f0b5b` 提交。
- 真机：A-B 同发端到端**尚未验证**，需用户在 emulator-5556 配合挂机确认；当前仅单元/组件级保证。
- 备注：提交过程中两次 `git commit` 偶发超时（无锁、无 hook、无遗留进程、无 GPG 签名），第三次正常完成，判断为偶发系统卡顿（杀毒扫描/磁盘 IO），非仓库问题。
