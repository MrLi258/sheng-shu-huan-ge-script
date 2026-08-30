# Spec 04 恢复、收敛与验收记录

日期：2026-08-30。仅记录已核查的实现和测试；真实游戏验收不以仿真替代。

## 上下文恢复与技能流程

读取 git status / diff、README、项目宪章、Spec 04 的 spec、plan、research、data-model、contracts、tasks 和 requirements。仓库没有 AGENTS.md。保留此前 Spec 02/03 未提交修改，本轮不改 Spec 03、不回滚用户素材、不提交本地配置。
既有 specify → clarify → plan → tasks 文档继续有效；使用 speckit-converge 对照代码补充 T037–T044，再按 speckit-analyze 复核、speckit-implement 实施。requirements 13 项已通过。

## 已补齐的软件能力

- 18 种节点的顶层及嵌套参数描述、默认值、范围、类型、示例，Loader 共用校验；OCR 数字阈值与运行时对齐。
- 结构化子画布、拖放排序、复制、多选、跨容器移动、布局撤销重做、备注、颜色尺寸、折叠、标签顺序和表达式补全；校验错误定位节点。
- 变量及引用、素材登记、目录浏览；四种网页采集、红蓝框、padding=0、OCR 300ms 防抖和预处理图、PNG/YAML 差异。
- 识别区域/中心/索引/置信度叠加，临时参数实验与确认应用。
- YAML 注释保留、节点 ID 合并、摘要冲突检测、绑定内容的一次性预览令牌、历史备份、双文件失败回滚。
- 断点、单步、调用栈、变量和截图、循环/等待事件、网页确认与场景选择；确认后重新定位；execute 核对任务与 serial；取消不再恢复或点击。
- 单设备互斥、会话设备选择预览、daemon 三种模式及弹窗监测/优先级、暂停恢复/停止、日志与失败图。
- 修正调试节点首次渲染偶发隐藏；修正任务中文名称被工作流名覆盖。
- 三份独立中文 HTML 手册及契约已同步；Spec 03 文件集合在 Spec 04 完整覆盖。

## Spec Kit 一致性分析与整改复核

| 编号 | 严重度 | 位置 | 分析结论与处理 |
|---|---|---|---|
| A01 | HIGH（已修复） | contracts/editor-api.md、tasks.md | 文档仍称预览令牌未实现，任务指向不存在的概念服务文件；已按实际 server/documents 模块同步 |
| A02 | HIGH（已修复） | workflow/descriptors.py | OCR threshold 整数被字符串校验拒绝；已统一允许 none/otsu/0..255，并增加成功/失败回归 |
| A03 | HIGH（已修复） | web/src/Modules.tsx | 调试节点初始尺寸未测量导致偶发隐藏；显式尺寸后浏览器重复通过 |
| A04 | MEDIUM（已修复） | research.md、data-model.md、contracts | 推送与控制协议描述过时；更新为 WS 事件 + HTTP 控制/快照 |
| A05 | 待验收门禁 | T044 / 宪章 IV | 实际设备动作尚未获得安全按钮选择，不标记完成，不声称通过真实验收 |

17 条 FR 均映射到软件实现与任务；SC-001 至 SC-006 有自动化检查。当前复核没有发现未处理的 CRITICAL/HIGH 软件问题；这不是对未覆盖场景无缺陷的保证。T044 是独立未关闭的真实设备门禁。
任务清单共 47 项，46 项软件任务完成，1 项真实设备验收待完成。

## 最后验证

| 门禁 | 结果 |
|---|---|
| Python pytest | 90 passed |
| 前端组件 | 6 passed |
| Playwright | 5 passed，重复运行通过 |
| 浏览器范围 | 创建/保存/重载/撤销、截图采集/识别、断点/单步/confirm、execute 解锁单次仿真点击、拒绝确认零新增点击、daemon 生命周期、嵌套移动 |
| 400 行画布 | 浏览器测试限定 2 秒，已通过（含选择任务的该条测试约 0.68 秒） |
| tsc / Vite build | 通过，静态文件已随包生成 |
| compileall / CLI workbench help | 通过 |
| git diff --check | 通过；存在 Windows 换行提示，无空白错误 |
| uv build / 包内容检查 | wheel 和 sdist 成功；包含离线前端，不包含 node_modules 或本地任务素材 |
| 文档导航 / 参数 / 版本快照 | 自动测试通过 |
| 实际 doctor（只读） | emulator-5556 在线、720×1280、ADB/包名/场景/OCR 均通过 |

测试警告：Starlette TestClient 的 httpx 弃用提示、pytest 缓存目录权限提示；Vite 有单包超过500KB的提示。均不影响当前测试结果。
浏览器测试启动隔离临时目录与 FakeDevice，不读写真实游戏任务，不产生真实 ADB 点击。

## 仍需用户参与：T044

请指定一个没有付费/消耗风险的页面和安全按钮，之后按 doctor → 采集 → recognize → dry-run → confirm 断点调试 → execute 单次授权动作 → daemon 启动/暂停/停止逐项验收。
未收到该选择前不点击真实游戏；本轮只做 doctor 只读检查。真实验收结果由此处与 tasks.md 同步记录。

## 使用入口

```powershell
uv run shengshu-bot workbench --task daily-activity-exp
```

先读 workbench-user-guide.html（完整操作），再读 workflow-editor-guide.html（画布）和 yaml-configuration-guide.html（全部语法）。
