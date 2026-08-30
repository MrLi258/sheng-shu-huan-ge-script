# 任务清单：任务级步骤工作流引擎

**输入**：`specs/001-step-workflow-engine/` 中的规格与设计文档  
**测试要求**：规格和宪章明确要求自动化测试；测试任务先于对应实现。

## 阶段 1：准备与目录骨架

**目标**：建立模块、测试和任务素材骨架，不改变现有运行行为。

- [X] T001 创建工作流子包并导出公共类型，新增 `src/shengshu_bot/workflow/__init__.py`
- [X] T002 [P] 创建分层测试夹具入口，新增 `tests/unit/conftest.py`、`tests/integration/conftest.py`、`tests/contract/conftest.py`、`tests/cli/conftest.py`
- [X] T003 [P] 创建任务素材说明与空目录占位，新增 `assets/tasks/README.md`、`assets/tasks/daily-signin/pages/.gitkeep`、`assets/tasks/daily-signin/actions/.gitkeep`

---

## 阶段 2：基础能力（阻塞全部用户故事）

**目标**：完成共用定义、时间抽象、清单基础加载和可编排假设备。

- [X] T004 [P] 编写任务、页面、动作、步骤、尝试记录和状态转换模型测试，新增 `tests/unit/test_workflow_models.py`
- [X] T005 [P] 编写可注入单调时钟及无真实等待测试，新增 `tests/unit/test_workflow_clock.py`
- [X] T006 实现工作流定义、运行状态、尝试记录、枚举和值对象，新增 `src/shengshu_bot/workflow/models.py`
- [X] T007 实现生产时钟与可注入 `Clock`/`Sleeper`，新增 `src/shengshu_bot/workflow/clock.py`
- [X] T008 编写 YAML 必填字段、重复 ID、引用和参数聚合校验测试，新增 `tests/unit/test_workflow_loader.py`
- [X] T009 实现任务清单基础解析与聚合校验，新增 `src/shengshu_bot/workflow/loader.py`
- [X] T010 扩展 FakeDevice 以按动作推进截图、记录点击/滑动并模拟断线，修改 `src/shengshu_bot/device.py` 和 `tests/test_device.py`

**检查点**：定义可从 YAML 构建，FakeDevice 可确定性驱动后续测试。

---

## 阶段 3：用户故事 1——按页面状态可靠执行有序步骤（P1）🎯 MVP

**目标**：严格执行“前置页面 → 动作定位 → 安全动作 → 后置页面”，成功后才进入下一步。

**独立测试**：三步骤模拟任务动作顺序完全一致；错误前置页面、低置信度、页面零命中及后置未出现时均不执行后续动作；父页面与内嵌页面同时命中时可按预期页面继续。

### 测试

- [X] T011 [P] [US1] 编写多锚点、未知页面及父子页面同时命中的识别测试，新增 `tests/unit/test_page_recognizer.py`
- [X] T012 [P] [US1] 编写 click/swipe、偏移、边界、禁区相交及三种运行模式测试，新增 `tests/unit/test_action_executor.py`
- [X] T013 [P] [US1] 编写三步骤顺序、前置失败、后置失败和同页前后重新截图测试，新增 `tests/integration/test_ordered_workflow.py`

### 实现

- [X] T014 [US1] 实现只扫描当前任务锚点并返回完整 Page ID 命中集合或未知结果的识别器，新增 `src/shengshu_bot/workflow/recognizer.py`
- [X] T015 [US1] 实现实时目标定位、click/swipe、安全几何及运行模式守卫，新增 `src/shengshu_bot/workflow/actions.py`
- [X] T016 [US1] 实现单次尝试、严格步骤顺序、动作后验证和全步骤成功判定，新增 `src/shengshu_bot/workflow/executor.py`
- [X] T017 [US1] 在任务结果中暴露步骤状态与尝试记录并保持既有状态兼容，修改 `src/shengshu_bot/models.py` 和 `src/shengshu_bot/workflow/executor.py`
- [X] T018 [US1] 运行用户故事 1 测试并修复失败，执行 `uv run pytest tests/unit/test_page_recognizer.py tests/unit/test_action_executor.py tests/integration/test_ordered_workflow.py`

**检查点**：三步骤任务可独立完成，MVP 具备安全有序执行能力。

---

## 阶段 4：用户故事 2——失败步骤可控重试并提供诊断（P2）

**目标**：限次、限时重试当前步骤，每次重新验证定位；最终失败停止任务并保留现场。

**独立测试**：前两次后置失败、第三次成功；持续失败时总尝试数为 `1 + max_retries`、后续步骤零动作并生成失败记录和截图。

### 测试

- [X] T019 [P] [US2] 编写稳定等待、轮询、超时、成功重试、重试耗尽及各类可重试错误测试，新增 `tests/unit/test_workflow_retry.py`
- [X] T020 [P] [US2] 编写首次/后续截图分辨率不符、截图失败、断线、安全拒绝、确认取消、失败截图和状态映射测试，新增 `tests/integration/test_workflow_failures.py`

### 实现

- [X] T021 [US2] 每次截图均校验 720×1280，每次重试重新截图、识别前置页和定位动作，并用注入时钟实现等待轮询，修改 `src/shengshu_bot/workflow/executor.py`
- [X] T022 [US2] 区分可重试错误与断线、安全拦截、取消等终止错误，修改 `src/shengshu_bot/workflow/actions.py` 和 `src/shengshu_bot/workflow/executor.py`
- [X] T023 [US2] 记录任务/步骤/尝试/识别/动作状态并保存有效失败画面，修改 `src/shengshu_bot/workflow/executor.py` 和 `src/shengshu_bot/models.py`
- [X] T024 [US2] 实现六类 TaskResult 的确定性映射及完成页集合相交的 already-done 预检，修改 `src/shengshu_bot/workflow/executor.py`
- [X] T025 [US2] 运行用户故事 2 测试并修复失败，执行 `uv run pytest tests/unit/test_workflow_retry.py tests/integration/test_workflow_failures.py`

**检查点**：延迟页面可恢复，终止失败均停止后续动作并提供诊断。

---

## 阶段 5：用户故事 3——每个任务独立管理视觉素材（P3）

**目标**：任务只加载自己的 YAML、页面锚点和动作模板；采集、识别和执行均支持任务作用域。

**独立测试**：两个任务各有十个且包含同名/相似素材，运行任一任务时另一任务零候选；无效引用在设备动作前报告。

### 测试

- [X] T026 [P] [US3] 编写 Schema、缺失文件、跨任务引用、绝对路径和 `..` 越界测试，新增 `tests/contract/test_task_manifest.py`
- [X] T027 [P] [US3] 编写双任务同名模板隔离测试，新增 `tests/integration/test_task_asset_isolation.py`
- [X] T028 [P] [US3] 编写采集器按 task/role/name 保存的测试，修改 `tests/test_collector.py`
- [X] T029 [P] [US3] 编写通用 run、任务级 recognize、参数错误和退出码测试，修改 `tests/test_cli.py`

### 实现

- [X] T030 [US3] 实现任务根路径约束、素材存在性、跨引用及 Schema 对齐校验，修改 `src/shengshu_bot/workflow/loader.py`
- [X] T031 [US3] 扩展视觉引擎按任务加载模板且不扫描全局素材，修改 `src/shengshu_bot/vision.py`
- [X] T032 [US3] 为采集器增加 task、role、name 并保存到任务 pages/actions，修改 `src/shengshu_bot/collector.py`
- [X] T033 [US3] 扩展 CLI 支持 `run <task-id>`、任务级 recognize/capture-ui 和旧命令提示，修改 `src/shengshu_bot/cli.py`
- [X] T034 [US3] 创建无真实截图的 `task.example.yaml`，让签到适配器加载本地 `task.yaml`，并在清单/素材缺失时于设备动作前给出复制示例和采集提示，新增 `assets/tasks/daily-signin/task.example.yaml`，修改 `src/shengshu_bot/tasks/daily_signin.py`
- [X] T035 [US3] 编写迁移后签到的 dry-run、confirm、execute、already-done 和失败截图测试，修改 `tests/test_task.py`
- [X] T036 [US3] 运行用户故事 3 测试并修复失败，执行 `uv run pytest tests/contract/test_task_manifest.py tests/integration/test_task_asset_isolation.py tests/test_collector.py tests/test_cli.py tests/test_task.py`

**检查点**：任务素材、采集、识别和执行完全隔离，每日签到成为示范任务。

---

## 阶段 6：完善与跨故事验收

- [X] T037 [P] 用中文更新工作流架构、素材目录、YAML 字段和模板角色说明，修改 `README.md`
- [X] T038 [P] 将实施后的命令、预期结果和故障排查更新为中文，修改 `specs/001-step-workflow-engine/quickstart.md`
- [X] T039 [P] 增加最多 50 个任务内模板的隔离测试，并在开发基准机记录且断言单次页面识别或动作定位不超过 1 秒，新增 `tests/integration/test_workflow_performance.py`
- [X] T040 执行全量回归并修复全部失败，运行 `uv run pytest`
- [ ] T041 按中文指南在 720×1280 雷电实例依次完成 doctor、采集、recognize、dry-run、confirm；仅在 confirm 全流程通过且用户再次显式授权时验证 execute，并记录到 `specs/001-step-workflow-engine/validation.md`
- [X] T042 审查 Git 差异，确认无本地配置、真实截图、日志、失败截图和敏感产物，执行 `git status --short` 和 `git diff --check`

---

## 依赖关系与执行顺序

- 阶段 1 → 阶段 2；阶段 2 阻塞全部用户故事。
- 推荐顺序为 US1 → US2 → US3；US1 是 MVP。
- US2 的重试执行器依赖 US1 基本链路，但可独立验收失败与恢复场景。
- US3 的素材隔离测试和加载器可在阶段 2 后并行；通用 CLI 和签到迁移依赖 US1/US2。
- 阶段 6 依赖三个用户故事全部完成。

```text
准备 → 基础能力 → US1（有序步骤 MVP） → US2（重试与诊断）
                         └──────────────→ US3（素材隔离与迁移）
US1 + US2 + US3 → 全量验收
```

## 可并行执行示例

- US1：T011、T012、T013 可并行；随后按 T014 → T015 → T016/T017 → T018。
- US2：T019、T020 可并行；随后按 T021 → T022 → T023/T024 → T025。
- US3：T026–T029 可并行；T031 与 T032 可在 T030 后分别实施；最后执行 T033–T036。

## 实施策略

1. 完成准备与基础阶段。
2. 交付并独立验证 US1，形成安全有序执行 MVP。
3. 加入 US2 的重试、超时和诊断能力。
4. 加入 US3 的任务级素材、通用 CLI 和签到迁移。
5. 完成全量测试、真实设备 confirm 验收及 Git 安全检查。

## 格式与完整性自检

- 共 42 项任务，全部采用 `- [ ] Txxx [P?] [US?] 描述 + 文件路径/命令` 格式。
- US1：8 项；US2：7 项；US3：11 项；其余为准备、基础及跨故事验收。
- 用户故事任务均有故事标签，测试先于实现，并提供独立测试标准。
- 本文以及后续新生成的 Spec Kit 文档默认使用中文；代码标识、命令、路径和既有接口名保留原文。
