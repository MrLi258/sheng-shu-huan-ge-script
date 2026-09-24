# AGENTS.md

本文件是所有 AI 编码助手（Codex / Doubao 等）进入本仓库的统一入口，只记录稳定、低频变化的信息。当前进度与未完成事项见 `docs/handoff/` 最新一份交接文档。

## 项目简介

《圣树唤歌》手游视觉自动化框架（shengshu-bot）：通过雷电模拟器 ADB 截图（720×1280），用 OpenCV 模板匹配 + RapidOCR 做视觉识别，按 schema v2 工作流执行任务；内置场景识别返回路线、弹窗抢占与嵌套处理、单/多账号调度，并提供本地可视化工作台（FastAPI + React）。

## 技术栈与常用命令

- Python 3.12（要求 `>=3.12,<3.13`），包管理用 **uv**；前端在 `web/`，用 **pnpm**（React 19 + Vite + @xyflow/react）。

```powershell
# 安装（含全部可选依赖）
uv sync --extra dev --extra ocr --extra workbench

# 后端测试（合并门槛，必须全绿）
uv run pytest
uv run pytest tests/test_nested_popups.py   # 跑单个文件

# 前端（在 web/ 目录）
pnpm test          # vitest 组件测试
pnpm build         # tsc -b && vite build，产物输出到 src/shengshu_bot/workbench/static
pnpm e2e           # playwright e2e（需先构建并启动工作台）

# CLI
uv run shengshu-bot doctor        # 环境自检
uv run shengshu-bot workbench     # 启动可视化工作台
uv run shengshu-bot run --task <id> --execution-mode dry-run|confirm|execute
```

## 架构地图

- `src/shengshu_bot/workflow/`：schema v2 工作流引擎。`loader.py` 加载校验、`models.py` 节点模型、`executor.py` 节点执行与 `_checkpoint` 抢占检查点、`library.py` 节点函数库、`expressions.py` 表达式白名单求值。
- `src/shengshu_bot/orchestration/`：调度层。`scheduler.py` 单账号 routine/scheduled/random 调度；`arbiter.py` 运行时仲裁（弹窗优先于计划任务）；`interrupts.py` 弹窗定义与识别；`popup_monitor.py` 弹窗监测守护线程（只检测不动作，周期 30s 发 `popup-monitor-stats`）；`popup_handler.py` 嵌套弹窗处理（`NestedPopupHandler` + `action_gate` 动作前门禁，点击前强制 fresh-screenshot 复核）；`account_scheduler.py` 多账号串行与自由生命周期图；`account_config.py`/`account_state.py`/`daily_state.py` 账号与每日完成状态。
- `src/shengshu_bot/scenes/`：场景识别（`recognizer.py`）与返回路线（`recovery.py`）。
- `src/shengshu_bot/vision.py`：OpenCV 模板匹配与 OCR 封装；`device.py`：ADB 设备层（`SynchronizedDevice` 串行锁、`FakeDevice` 合成图测试）；`accounts.py` 账号池。
- `src/shengshu_bot/frame.py`：帧源抽象。`FrameSource` 协议、`OnDemandFrameSource`（按需 screencap，兼作降级兜底）、`StreamFrameSource`（minicap 常驻帧流、帧龄看门狗、断线自动降级）、`FrameDiffer` 静止帧差、`build_frame_source` 单一工厂。
- `src/shengshu_bot/workbench/`：FastAPI 工作台（`server.py` 路由、`daemon.py` 守护装配、`*_documents.py` 各资源文档接口）；`static/` 是前端**构建产物**（源码在 `web/`，随包入库）。
- `assets/tasks|scenes|interrupts/`：任务、场景、弹窗的截图素材与 yaml/json 配方（已纳入版本控制）。
- `specs/`：Spec Kit 规格文档（001–007）；`.specify/memory/constitution.md` 是项目宪章（五原则），大改动先走 Spec Kit 流程（见 `.agents/skills/speckit-*`）。
- `config/`：仅 `*.example.yaml` 入库；真实配置与凭据不入库。

## 铁律与非显见约束

1. **任务 schema_version 必须为 2**，加载器拒绝 v1（`workflow/loader.py`）；workflows 必须显式声明 inputs/outputs。
2. **执行授权三级**：dry-run（只计划）→ confirm（逐步确认）→ execute（自动）。涉及真实设备/账号的动作必须有显式授权；禁点区（forbidden regions）任何节点不得点击。
3. **测试是合并门槛**：后端 `pytest` 全绿、前端 `pnpm build` 通过；真机验证状态必须在交接文档中如实标注，未验证不得声称通过。
4. **改前端源码必须重新 `pnpm build` 并提交 `workbench/static/` 产物**，否则工作台运行的是旧界面。
5. **素材入库**：`assets/` 下 png/yaml/json 随代码提交（功能不可分割）；`assets/.trash/`（回收站）、`.history/`、`config/` 真实配置、`account-completion-state.json`、`logs/`、`screenshots/`、各类临时构建目录（`web/dist-*/`、`dist-rebuild/`、`build-static/`、`.tmp-*/`）不入库。
6. 弹窗处理线程只检测不动作；任何点击前必须以 fresh screenshot 复核，禁止在监测线程直接操作设备。
7. 单台真机/模拟器：ADB 与工作台端口是单例，即使多工作区并行写代码，真机验收也必须串行。

## AI 协作协议（Codex / Doubao 通用）

- **开工**：读本文件 → `docs/handoff/` 最新一份 → 相关 `specs/*/tasks.md` → `git status`。
- **分支**：`main` 保持可运行、不直接推；按目标开短分支（`feat/xxx`、`fix/xxx`），完成后提 MR，合并即删；不按人开长期分支。同一目标赛马可开双候选分支，败者废弃。同机并行用 `git worktree add`。
- **提交**：小步提交，代码/素材/构建产物/文档分开，使用 `feat:/fix:/chore:/docs:` 前缀；提交信息说明 why。
- **MR 准入清单**：pytest 全绿 + 前端 build 通过 + handoff 已更新 + 素材变更随 MR。
- **收工**：跑验证 → 提交干净工作区 → 在 `docs/handoff/` 写交接（模板见 `docs/handoff/TEMPLATE.md`）。
- 不替对方 rebase/reset 未看过的提交；不修改授权范围外的东西（真实设备、真实 config、账号数据）。

## 文档索引

- `README.md`：安装与快速开始
- `.specify/memory/constitution.md`：项目宪章
- `specs/001-*` ~ `specs/007-*`：各功能规格（spec/plan/tasks/research/verification 与用户指南 HTML）
- `docs/handoff/`：AI 会话交接日志
- `docs/popup-detection.md`：弹窗近实时检测与处理机制（帧源/门禁/探针/熔断/超时）
- `docs/`：其他手册（配置、调度、场景、工作台、视觉、术语表）
