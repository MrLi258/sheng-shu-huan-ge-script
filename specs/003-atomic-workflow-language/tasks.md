# 任务：原子化工作流语言与场景路由

## Phase 1：基础准备

- [X] T001 更新 schema v2 包结构与公共导出到 src/shengshu_bot/workflow/__init__.py
- [X] T002 [P] 建立纯 OCR 包结构于 src/shengshu_bot/ocr/
- [X] T003 [P] 建立视觉扩展包结构于 src/shengshu_bot/extensions/tasks/
- [X] T004 [P] 建立场景包结构于 src/shengshu_bot/scenes/

## Phase 2：公共基础

- [X] T005 先编写强类型变量与表达式契约测试 tests/unit/test_expression_v2.py
- [X] T006 实现强类型值存储 src/shengshu_bot/workflow/values.py
- [X] T007 实现安全表达式解释器 src/shengshu_bot/workflow/expressions.py
- [X] T008 重写 schema v2 节点模型 src/shengshu_bot/workflow/models.py
- [X] T009 重写 schema v2 加载与静态验证 src/shengshu_bot/workflow/loader.py

## Phase 3：用户故事 1——控制流

- [X] T010 [US1] 编写递归 if/while/break/continue 测试 tests/unit/test_control_flow_v2.py
- [X] T011 [US1] 实现递归控制信号与工作流调用 src/shengshu_bot/workflow/executor.py
- [X] T012 [US1] 实现 set、sleep、assert、return、fail、noop 节点 src/shengshu_bot/workflow/executor.py

## Phase 4：用户故事 2——OCR、Regex 与原子动作

- [X] T013 [P] [US2] 编写 OCR/regex 默认值测试 tests/unit/test_ocr_regex_v2.py
- [X] T014 [P] [US2] 编写动作视觉债务测试 tests/integration/test_atomic_actions_v2.py
- [X] T015 [US2] 将 RapidOCR 改为纯 OCR 服务 src/shengshu_bot/ocr/service.py
- [X] T016 [US2] 实现 ocr 与 regex 节点 src/shengshu_bot/workflow/executor.py
- [X] T017 [US2] 重写 click、swipe、match、wait-until 原子执行 src/shengshu_bot/workflow/executor.py

## Phase 5：用户故事 3——视觉匹配与扩展

- [X] T018 [P] [US3] 编写多目标去重排序测试 tests/unit/test_vision_find_all.py
- [X] T019 [P] [US3] 编写视觉扩展注册与隔离测试 tests/unit/test_vision_extensions.py
- [X] T020 [US3] 实现 VisionEngine.find_all 和选择规则 src/shengshu_bot/vision.py
- [X] T021 [US3] 实现视觉函数注册、发现与类型化返回 src/shengshu_bot/extensions/registry.py
- [X] T022 [US3] 实现截图版本坐标及 click 消费校验 src/shengshu_bot/workflow/values.py

## Phase 6：用户故事 4——场景库

- [X] T023 [P] [US4] 编写层级场景识别测试 tests/unit/test_scene_recognizer.py
- [X] T024 [P] [US4] 编写场景歧义与恢复测试 tests/integration/test_scene_recovery.py
- [X] T025 [US4] 实现场景定义和加载器 src/shengshu_bot/scenes/loader.py
- [X] T026 [US4] 实现层级识别、排名和诊断 src/shengshu_bot/scenes/recognizer.py
- [X] T027 [US4] 用共享工作流替换旧主页恢复 src/shengshu_bot/scenes/recovery.py
- [X] T028 [US4] 添加场景库示例 assets/scenes/README.md

## Phase 7：用户故事 5——调度与弹窗

- [X] T029 [P] [US5] 编写 main 返回值调度测试 tests/integration/test_scheduler_v2.py
- [X] T030 [US5] 删除 probe 并改写调度器 src/shengshu_bot/orchestration/scheduler.py
- [X] T031 [US5] 将弹窗处理迁移到原子工作流 src/shengshu_bot/orchestration/popup_handler.py
- [X] T032 [US5] 更新 CLI 加载和运行 schema v2 src/shengshu_bot/cli.py

## Phase 8：清理和文档

- [X] T033 删除旧 readers、旧恢复、旧模型、旧示例和对应测试
- [X] T034 重写任务示例 assets/tasks/dynamic-challenge/task.example.yaml
- [X] T035 更新 README.md 和 specs/003-atomic-workflow-language/quickstart.md
- [X] T036 重写 specs/002-runtime-orchestration/yaml-configuration-guide.html 为 schema v2
- [X] T037 运行 pytest、编译、CLI help 和 git diff --check

## 依赖顺序

T001-T009 阻塞所有用户故事；US1、US2 完成后才能实现 US3；US3 阻塞场景库；调度集成依赖执行器和场景恢复。所有测试任务先于对应实现任务。

## 独立验收

- US1：无设备即可执行变量和嵌套控制流。
- US2：FakeDevice 完成 OCR/regex/动作验证闭环。
- US3：自定义函数返回 point 并由安全 click 消费。
- US4：合成场景树识别和恢复。
- US5：FakeClock 调度 main 返回状态并响应抢占。


