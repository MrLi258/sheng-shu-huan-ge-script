# 交接：校验错误定位增强 + 素材↔模板注册双向对账（治本）

- 日期：2026-09-26
- 操作者：doubao
- 分支：feat/fallback-policy-switch（本地提交，**未 push**，等用户校验 fallback；MR !6 已存在，push 后自动更新）
- 对应 spec：spec008-low-latency-execution（平台打磨阶段）

## 本次目标

1. 校验/运行报错信息过粗：仅给一个节点 ID，无法定位到具体任务/工作流/节点。
2. 「未知模板 / 模板下拉取不到已采集素材」：已采集 PNG（如 sort-inventory 的 states/smelt-btn.png、choose-serv 的 red-packet-float1/2）未登记进 raw.templates。用户明确要**通用强绑定机制**：PNG 采集即注册、文件在注册在、删图即删注册，不依赖是否被 matches 引用或是否走标准采集流程；并否定“仅针对某任务 / 仅 matches 引用才登记 / 前端视图补丁”。

## 已完成

- loader 错误定位（提交 SHA：29864b3，改动：src/shengshu_bot/workflow/loader.py）
  - parse_nodes 每个节点用 mark_start 记录错误起始区间，统一加 任务/工作流/节点 三级前缀；嵌套节点不重复叠加；finalize_errors 闭包处理顶层错误；3 处 raise 接入。
- 模板双向对账（提交 SHA：ce50b08，改动：workbench/documents.py、tests/test_reconcile_templates.py）
  - reconcile_templates_raw（核心，直接改 raw dict）：**反注册**——登记的 file 已不在磁盘则删（含越界/丢失，直接判文件存在性）；**补注册**——states/actions 顶层 PNG 无任何登记指向则登记，id 取 stem，冲突用 stem-2/stem-3，已登记自定义项原样保留。
  - reconcile_template_assets（文本版，preview 落盘，preserve_comments 保注释）。
  - _load_uncached：读取即做内存对账（不改 text/revision，source_revision 仍锚定磁盘）。
  - _asset_template_entry：沿用 assets.metadata.json 的 threshold（默认 .86）/region/offset，仅识别合法键，其余字段不进入模板。
  - 只扫 states/actions 顶层；anchors 锚点不纳入（注册位置是 scene.yaml/interrupt.yaml 的 anchors，不是 raw.templates）。
  - PopupDocumentService/SceneDocumentService 继承 TaskDocumentService 且未重写 load/preview，对账放基类即自动覆盖 task/scene/popup 三类文档。
- 回退第一阶段前端补丁（__templateAssets：FieldInput.tsx、CatalogPanel.tsx、App.tsx）；前端源码与 static 构建产物均回到 main（build hash 恢复 index-CwZKzuUL.js），**无净前端改动**。

## 验证状态

- 后端 pytest：**全绿 620 passed**（含新增 9 项对账测试），1 warning（无关）。
- 前端 vitest：通过（exit 0）；pnpm build：成功，产物与 main 一致（无净改动）。
- 真实目录对账脚本验证：sort-inventory 补登记 smelt-btn；choose-serv 补登记 notice-popup / notice-popup-close-btn（red-packet-float1/2 已在磁盘注册中）。
- 真机 / UI 验证：**未做（需用户重启工作台实测）**。待测：
  1. sort-inventory 右侧 click 模板下拉直接能选 smelt-btn 及全部 states/actions 素材；
  2. choose-serv 条件下拉能选 float1/2、保存不再报未知模板；
  3. 保存后在素材管理确认默认 threshold/region（.86 或沿用 metadata），按需调整；
  4. 删除某 PNG 后对应注册同步消失。

## 未完成与下一步（按优先级）

1. 用户重启工作台做上述 UI/真机实测（fallback 分支校验的一部分）。
2. 实测通过后 push feat/fallback-policy-switch（MR !6 自动更新）→ 评审合并。
3. task.yaml 的 14 节点 OCR-click 修复**已写入工作区文件、未提交**：boss-cross-nation-boss-elf(9)、friendship-flower(3)、input-login(2)；因与用户其他在制品（YAML 折行重排、retry 块删除）混在同一文件无法干净剥离，待用户整体确认工作流后再处理。
4. spec008 工作流侧效率项 L1–L5（见 docs/performance-tuning.md）未做。
5. stash@{0}（备注 wip-tasks-interrupts-while-validating-fallback）保留勿丢。

## 决策记录

- 对账权威 = 磁盘 states/actions 下 PNG（文件系统），而非 matches 引用或前端视图：可覆盖任何让 PNG 出现/消失的路径（标准采集、剪贴板粘贴、文件复制/同步），最彻底、对所有任务统一生效。
- 反注册直接判 (root/file) 是否存在（含 is_relative_to 越界检查），不依赖目录枚举口径；补注册只对 states/actions 顶层 glob，避免误删子目录注册或误登记 anchors。
- load 内存对账 + preview 落盘：读取仅 glob+stat（开销极小），保存才固化；revision 仍锚定磁盘，并发保存的 source_revision 校验不受影响。
- 回退前端 __templateAssets：后端注入后 raw.templates 已完整，前端补丁冗余，保持单一权威、减少未来 agent 困惑。
- 提交用 git commit --only 并以 -F 文件传 message：精确提交目标路径、不夹带 index 中约 15 个已暂存在制品，同时规避 PowerShell 中文引号被截断。

## 给下一个 agent 的注意事项

- Edit 工具要求目标文件被单次 Read 完整覆盖；documents.py（约 540 行）可一次读全，分段读会导致 Edit 报 “File has not been read yet”。
- 工作区与 index 有大量用户在制品（约 60 个：interrupts、tasks、_diag/_scan、artifacts/、新素材等），**严禁 git add . / 改 / 提交**；提交一律用 --only 显式路径。
- friendship-flower/task.yaml 的 diff 中有 3 处 click（target.variable、candidate_validation:none）的 retry 块被删除，并伴随大量 YAML 折行重排，疑似前端编辑/保存产生，**未代恢复**，请提醒用户确认是否有意。
- input-login 是把 recheck_ocr: false 删除（走默认值 true）而非显式写 true。
- emulator-5556 用户在跑多账号，严格只读；真机验收单台串行。
- 勿主动提已搁置项：F3 模板匹配改灰度、日志体系增强、.gitignore 素材方案、原 US2（ROI/位置缓存）。
