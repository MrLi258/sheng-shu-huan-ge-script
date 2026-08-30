# 任务：动态任务运行时、定时调度与弹窗抢占

**输入**：`specs/002-runtime-orchestration/` 下的规格、计划、研究、数据模型和契约  
**测试策略**：严格测试先行；真实设备只执行 confirm 验收。

## 阶段 1：准备

- [X] T001 在 `pyproject.toml` 中增加 RapidOCR/ONNX 可选依赖组、固定兼容范围并保持现有默认安装可用
- [X] T002 [P] 在 `.gitignore` 中忽略本地自动化配置、系统素材和真实弹窗素材
- [X] T003 [P] 创建 `config/automation.example.yaml`、`assets/system/home/home.example.yaml` 和 `assets/interrupts/interrupt.example.yaml` 示例

## 阶段 2：共享基础

- [X] T004 在 `src/shengshu_bot/runtime.py` 增加 PREEMPTED、运行变量和抢占异常/令牌模型
- [X] T005 [P] 在 `src/shengshu_bot/orchestration/state.py` 创建进程内任务状态、进度、事件和只读快照存储
- [X] T006 [P] 在 `src/shengshu_bot/orchestration/clock.py` 创建可注入墙钟/单调时钟接口与假时钟
- [X] T007 在 `src/shengshu_bot/device.py` 实现符合 AndroidDevice 的 SynchronizedDevice 串行装饰器
- [X] T008 在 `src/shengshu_bot/orchestration/__init__.py` 汇总稳定公共接口

**检查点**：基础状态、时钟、抢占和设备锁可被所有用户故事复用。

## 阶段 3：用户故事 1——OCR、条件与次数循环（P1，MVP）

**目标**：从游戏文本重建整数变量，按页面/变量分支，并安全执行有限次数循环。

**独立测试**：假 Reader 依次返回 `2/2 → 1/2 → 0/2` 时执行两轮；零次直接完成；停滞和解析失败零额外动作。

### 测试

- [X] T009 [P] [US1] 在 `tests/unit/test_reader_parsers.py` 编写中文次数、全角符号、duration、非法字段和置信度测试
- [X] T010 [P] [US1] 在 `tests/contract/test_dynamic_task_manifest.py` 编写 reader、read/if/progress-loop/complete、缺少显式type和非法嵌套清单测试
- [X] T011 [P] [US1] 在 `tests/unit/test_conditions.py` 编写页面、整数、all/any/not、未知变量测试
- [X] T012 [P] [US1] 在 `tests/integration/test_dynamic_workflow.py` 编写零次、两轮、停滞、上限、读取失败和重建进度测试

### 实现

- [X] T013 [P] [US1] 在 `src/shengshu_bot/readers/models.py` 实现 ReaderSpec、ReaderResult、预处理和解析模型
- [X] T014 [P] [US1] 在 `src/shengshu_bot/readers/parsers.py` 实现文本规范化、命名整数正则和 HH:MM:SS 解析
- [X] T015 [US1] 在 `src/shengshu_bot/readers/base.py` 和 `registry.py` 实现 Reader 协议、注册表及假/固定文本读取器支持
- [X] T016 [US1] 在 `src/shengshu_bot/readers/rapidocr_reader.py` 实现可注入引擎、延迟加载、本地模型校验的 RapidOCR 适配器和图像预处理
- [X] T017 [US1] 在 `src/shengshu_bot/workflow/models.py` 增加节点、条件、Reader引用和任务进度定义
- [X] T018 [US1] 在 `src/shengshu_bot/workflow/conditions.py` 实现受限条件求值器
- [X] T019 [US1] 扩展 `src/shengshu_bot/workflow/loader.py` 以解析并聚合校验动态节点树，拒绝缺少显式type的旧步骤
- [X] T020 [US1] 重构 `src/shengshu_bot/workflow/executor.py` 为递归节点执行器，实现read、if、complete和安全检查点
- [X] T021 [US1] 在 `src/shengshu_bot/workflow/executor.py` 实现progress-loop每轮重读、进度重建、停滞与硬上限
- [X] T022 [US1] 更新 `src/shengshu_bot/workflow/__init__.py`、`src/shengshu_bot/cli.py` 和 doctor 检查以暴露Reader注入、验证本地OCR模型并保持现有run行为

## 阶段 4：用户故事 2——倒计时普通调度（P2）

**目标**：持续选择可运行普通任务，依据游戏倒计时等待并在到期后重新探测。

**独立测试**：三个任务分别处于 ready、waiting、completed 时只运行 ready；候选时间到达后先探测，失败时退避且不阻塞其他任务。

### 测试

- [X] T023 [P] [US2] 在 `tests/contract/test_automation_config.py` 编写普通任务优先级、探测退避、profile弹窗白名单、任务收窄规则和错误配置测试
- [X] T024 [P] [US2] 在 `tests/unit/test_runtime_state.py` 编写状态更新、进度快照、订阅及内存重置测试
- [X] T025 [P] [US2] 在 `tests/integration/test_routine_scheduler.py` 编写ready/waiting/completed、到期复核、失败退避和空闲等待测试

### 实现

- [X] T026 [US2] 在 `src/shengshu_bot/orchestration/config.py` 实现 automation.yaml 普通任务、profile弹窗白名单和任务级收窄配置加载与聚合校验
- [X] T027 [US2] 在 `src/shengshu_bot/orchestration/probe.py` 实现任务可用性探测结果和倒计时候选时间计算
- [X] T028 [US2] 在 `src/shengshu_bot/orchestration/scheduler.py` 实现普通任务优先级选择、条件等待和到期重新探测
- [X] T029 [US2] 在 `src/shengshu_bot/cli.py` 增加 `daemon --profile --mode` 并支持可控停止

## 阶段 5：用户故事 3——定时任务抢占与提前完成（P3）

**目标**：在时间窗内抢占普通任务，任务完成即返回，截止时安全停止。

**独立测试**：可控时钟下验证开始抢占、提前完成、截止、窗口重叠和普通任务从主页重启。

### 测试

- [X] T030 [P] [US3] 在 `tests/unit/test_schedule_windows.py` 编写窗口边界、工作日、重叠排序和跨午夜拒绝测试
- [X] T031 [P] [US3] 在 `tests/unit/test_preemption.py` 编写优先级令牌、检查点和设备命令原子性测试
- [X] T032 [P] [US3] 在 `tests/integration/test_scheduled_preemption.py` 编写抢占、提前complete、截止及普通任务重启测试

### 实现

- [X] T033 [US3] 扩展 `src/shengshu_bot/orchestration/config.py` 解析定时窗口与优先级
- [X] T034 [US3] 在 `src/shengshu_bot/orchestration/arbiter.py` 实现线程安全中断优先级队列和PreemptionToken协作
- [X] T035 [US3] 扩展 `src/shengshu_bot/orchestration/scheduler.py` 实现窗口激活、截止和定时任务抢占
- [X] T036 [US3] 在 `src/shengshu_bot/orchestration/task_runner.py` 实现从主页运行、PREEMPTED映射、定时截止和普通任务重排

## 阶段 6：用户故事 4——弹窗处理和主页恢复（P4）

**目标**：后台发现白名单弹窗，唯一执行线程优先清除；任务交接前可靠恢复主页。

**独立测试**：四类安全检查点注入弹窗，旧坐标均不执行；连续弹窗串行清除；恢复失败重启后仍失败则停止。

### 测试

- [X] T037 [P] [US4] 在 `tests/contract/test_interrupt_manifest.py` 编写弹窗清单、任务开关、禁区、优先级和路径隔离测试
- [X] T038 [P] [US4] 在 `tests/unit/test_device_lock.py` 编写截图/动作串行和监控线程禁止动作测试
- [X] T039 [P] [US4] 在 `tests/integration/test_popup_interrupts.py` 编写动作前、确认后、轮询中、连续弹窗和处理失败测试
- [X] T040 [P] [US4] 在 `tests/integration/test_home_recovery.py` 编写白名单恢复、未知页面重启及最终停止测试

### 实现

- [X] T041 [US4] 在 `src/shengshu_bot/orchestration/interrupts.py` 实现全局弹窗定义加载、路径校验和识别器
- [X] T042 [US4] 在 `src/shengshu_bot/orchestration/popup_monitor.py` 实现只截图/提交请求的后台监控生命周期
- [X] T043 [US4] 在 `src/shengshu_bot/orchestration/popup_handler.py` 实现串行处理、消失验证、防递归和运行模式守卫
- [X] T044 [US4] 在 `src/shengshu_bot/orchestration/recovery.py` 实现已知页面恢复、应用重启和主页验证
- [X] T045 [US4] 集成 `src/shengshu_bot/orchestration/scheduler.py`、`task_runner.py` 与 `workflow/executor.py` 的弹窗优先级、旧证据失效和恢复路径

## 阶段 7：完善与跨领域验证

- [X] T046 [P] 更新 `README.md` 说明动态节点、OCR素材、automation.yaml、daemon、安全验收和故障诊断
- [X] T047 [P] 在 `assets/tasks/dynamic-challenge/task.example.yaml` 增加不含真实截图的动态任务示例
- [X] T048 在 `tests/integration/test_runtime_orchestration_e2e.py` 覆盖普通倒计时→定时抢占→弹窗→提前完成→恢复普通任务全链路
- [X] T049 执行 `uv run pytest`、覆盖率、compileall、CLI帮助、旧接口扫描和 `git diff --check`
- [X] T050 在 `specs/002-runtime-orchestration/validation.md` 记录自动验收结果，并将依赖真实OCR/弹窗素材的confirm步骤明确标为待用户验收，不伪报真实点击通过

## 依赖与执行顺序

- 阶段 1 → 阶段 2 → 用户故事 1；用户故事 2 依赖用户故事 1 的 Reader 与动态任务结果。
- 用户故事 3 依赖普通调度器和抢占令牌；用户故事 4 依赖仲裁器、设备锁和TaskRunner。
- 每个故事的测试必须先编写并观察失败，再实现对应代码。
- T050 是唯一需要真实模拟器的任务；其余任务必须可在 FakeDevice 下完成。

## 并行机会

- 标记 `[P]` 的测试、状态模型、时钟、文档和示例涉及不同文件，可在其依赖满足后并行。
- 工作流加载器与执行器、调度器与TaskRunner修改共享语义，应按任务编号串行。

## 增量策略

1. 先交付用户故事 1，现有CLI即可运行动态次数任务。
2. 再交付普通调度和定时抢占。
3. 最后加入后台弹窗与主页恢复，完成常驻运行时。

