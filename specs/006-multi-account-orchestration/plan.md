# Implementation Plan: 单设备多账号外层编排

**Branch**: `006-multi-account-orchestration` | **Date**: 2026-09-07 | **Spec**: [spec.md](spec.md)

## Summary

在现有单设备 Daemon 外增加一个串行账号编排层，账号凭据独立加密保存，账号方案以快照方式归属。v2 生命周期由 React Flow 图和现有 `WorkflowExecutor` 承担：平台固定执行原语，不固定登录、选服或身份业务角色；v1 的 `bootstrap/login/server/identity/logout` 仅作为兼容读取路径。新的外层负责账号顺序、图路由、boolean 身份门禁、首轮收敛和后续固定轮数，并把聚合状态暴露给调度中心。

## Technical Context

**Language/Version**: Python 3.12；前端 TypeScript/React

**Primary Dependencies**: 现有 FastAPI、PyYAML、OpenCV、React；不新增运行时依赖

**Storage**: 本地 YAML/JSON 文档；账号密码使用 Windows DPAPI 保护，非 Windows 环境使用明确配置的本地密钥文件并拒绝回显

**Testing**: pytest、FakeDevice、现有前端单元测试、生产构建

**Target Platform**: Windows、单台 720×1280 Android/ADB 设备

**Project Type**: 本地桌面工作台 + Python 执行引擎 + React 管理界面

**Performance Goals**: 账号切换保持单设备串行；状态刷新不阻塞设备执行；账号池 100 个以内可在一次刷新内返回

**Constraints**: 未知页面/身份不匹配/退出失败立即停止；密码不进入日志、事件或响应；保留单账号 profile 兼容行为；不实现验证码、风控或协议级登录

**Scale/Scope**: 一台设备、一个外层调度作业、启用账号按顺序执行；每账号多份方案但一次只启用一份

## Constitution Check

*GATE: PASS after the v1.1.0 amendment.*

- 视觉确认、设备抽象、禁点、dry-run/confirm/execute 和失败诊断继续复用现有门禁。
- 账号能力仅限单设备串行、用户显式授权；无并发、验证码绕过、风控规避或不可逆业务动作。
- 凭据只在账号存储层和运行时参数映射中出现，日志/事件/快照统一脱敏。
- 纯状态转换、加密包装和失败路径使用 FakeDevice/pytest；真实设备验收留给用户。

## Phase 0: Research Decisions

- 凭据保护：优先 Windows DPAPI；启动时无法解密则拒绝运行，不回退到明文。
- 方案关系：账号方案保存为创建时快照，不做实时继承合并。
- 工作流注入：沿用现有 `inputs` / workflow interface，增加受限的 `account.*` 映射解析。
- 生命周期图：节点类型限定为 `workflow`、`identity-gate`、`plan`、`safe-exit`、`done`、`fail`；Task/Workflow、输入映射和输出分支均由真实 interface 驱动，内部节点 ID 不暴露给用户。
- 调试闭环：单节点和全链路演练冻结草稿及依赖版本，复用现有运行会话、事件、确认、单步、继续和停止协议；前端必须轮询或订阅状态并高亮当前节点和连线。
- 运行状态：进程内保留当前外层会话状态；文档修改不影响已加载快照。

## Phase 1: Design

实体和状态详见 [data-model.md](data-model.md)，HTTP/UI 约定详见 [contracts/](contracts/)，验收路径详见 [quickstart.md](quickstart.md)。

## Project Structure

```text
src/shengshu_bot/
├── accounts.py                         # 加密账号存储与脱敏模型
├── orchestration/
│   ├── account_scheduler.py             # 外层账号状态机
│   └── account_state.py                 # 账号维度运行状态
└── workbench/
    ├── account_documents.py             # 账号/绑定文档服务
    ├── daemon.py                        # 兼容单账号并接入外层
    └── server.py                        # 账号与多账号运行 API

web/src/
├── AccountPoolPanel.tsx                 # 调度子页面账号池
└── Modules.tsx                          # 多账号启动与监控适配

tests/
├── test_accounts.py
├── test_account_scheduler.py
└── test_orchestration_documents.py
```

**Structure Decision**: 复用现有 Python/FastAPI/React 目录；新增账号层文件，不创建第二套工作流引擎、路由库或画布。

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|---|---|---|
| 外层账号状态机 | 现有 Scheduler 只保存单账号 `task_id` 状态，无法表达账号维度和切换阶段 | 直接把账号字段塞进 Scheduler 会破坏单账号兼容和状态键语义 |
