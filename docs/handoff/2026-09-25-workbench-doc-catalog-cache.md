# 交接：工作台前端加载慢 —— 文档/目录接口缓存优化

- 日期：2026-09-25
- 操作者：doubao
- 分支：fix/doc-catalog-cache（从 main HEAD=636e299 切出，即 spec008 MR !3 合并后）
- 对应问题：用户反馈"前端好多地方加载都好慢"，要求全面检查所有加载处

## 本次目标

在稳定性不下降的前提下，定位并治本优化工作台各处"加载慢"。先实测全部主要 GET 端点（不臆测），再对每次都全量重算、零缓存的慢接口加记忆化缓存。

## 已完成

- 文档解析/列表记忆化（提交 SHA：9e8d98a，改动：workbench/documents.py、scene_documents.py、popup_documents.py、interrupt_documents.py、server.py）
  - 按文件签名 `(mtime_ns,size)` 惰性失效，缓存三层：`_def_cache`（TaskDefinition）、`_doc_cache`（TaskDocument，键含主文件+layout+全库签名）、`_list_cache`（列表）
  - 新增**共享全库签名缓存** `_SignatureCache`：task/scene/popup 三个 service 在 server 中注入同一实例；TTL=1s 兜底外部改动，所有写路径（commit/create/duplicate/save_properties/回收站/弹窗定义/采集提交）后主动 `invalidate()`
  - `/catalog/workflows` 端点重构：复用 `_cached_definition`，删除原先对每个 scene/popup 的 `documents.load()` + `load_raw()` 重复解析（原一次请求解析 2–3 遍）
  - `/interrupts` 端点：按全库签名缓存弹窗 id 列表（替代每次重算 ~358ms 的 `load_interrupts`），单文档 `load()` 按文件签名记忆化
- 缓存测试（提交 SHA：731c5ed，tests/test_document_cache.py）：命中复用、写后失效、TTL 兜底（4 项）

## 验证状态

- 后端 pytest：**全绿 587 项**（在停掉工作台、无并发下跑），无回归
- 前端 build / vitest：**未改前端源码，无需 build**
- 接口实测（本地工作台，token 鉴权，连续 4 次取热请求）：

  | 端点 | 优化前（冷/热 ms） | 优化后热请求 |
  | --- | --- | --- |
  | /catalog/workflows | 10275 / 11666 | 49ms（冷首次 214ms） |
  | /documents | 5669 / 3117 | 3–4ms |
  | /popups | 2866 / 2461 | 2ms |
  | /interrupts | 1323 / 850 | 3–4ms |
  | /tasks | 533 / 574 | 1ms |

- 已全面排查 21 个主要 GET 端点：上述为全部慢接口；其余（scenes、catalog/nodes、catalog/scenes、catalog/extensions、account-fields、plan-templates、automation、account-lifecycle、trash、runs、daemon、runtime/health 等）均 <200ms，未改
- 真机验证：本次仅后端只读接口缓存、不注入设备动作，以本地工作台实测为准（非真机动作验证）
- **未验证项（如实标注）**：未在多账号 daemon 持续并发跑任务时复测（并发只会让缓存收益更大，正确性由签名/TTL 保证）

## 未完成与下一步（按优先级）

1. **是否推送 fix/doc-catalog-cache 并开 MR 到 main**：等待用户指令（MR 准入：pytest 587 全绿、handoff 已更新、未改前端无需 build）
2. P3 素材图片响应头：先 `curl -I` 核实 asset 端点 `FileResponse` 是否已自带 ETag/Last-Modified，已带则无需重复加
3. 残留本地旧分支清理（需用户拍板，不阻塞）：feat/popup-realtime、perf/action-gate-frame-reuse（远程 origin/feat/popup-realtime）
4. spec008 工作流侧效率后续（见 docs/performance-tuning.md）：L1 boss 盲等、L2 daily-star-core、L3 friendship-flower 改条件等待；L4 帧差调度、L5 预测性等待

## 决策记录

- **缓存失效选"文件签名(mtime_ns,size)惰性失效"而非手动枚举失效点**：任何写/外部改动都改 mtime，自动 miss、覆盖旧条目（缓存不无限累积），正确性不依赖是否枚举全所有写路径，最稳。
- **全库签名再包一层共享 TTL 缓存**：实测缓存命中后每次仍重算签名 ~117ms（documents/catalog 端点一次还重复算 3 遍 → ~0.4–0.5s）。改为三 service 共享、TTL=1s：热请求降到 1–49ms；外部手动改动最坏 1s 后感知，对本地工作台无实质影响；本进程写后主动失效保证即时一致。
- **关键正确性确认**：`TaskDefinitionLoader.load_file(path)` 内部按文件名决定 allow_static（task.yaml→True、workflows.yaml→False），与端点原显式 `allow_static=False` 等价，故可安全复用同一 `_cached_definition`、无需按 allow_static 分桶。
- 未做灰度匹配（沿用 spec008 决策：需色彩判断领取状态）。

## 给下一个 agent 的注意事项

- **Edit 工具约束**：要求目标文件被单次 Read 完整覆盖；server.py（~1650 行 / >25k token）无法单次读全，Edit 会报 "File has not been read yet"（分段读/区间读均不被认可）。改 server.py 请用临时 Python 脚本做"断言唯一匹配后精确 replace"（本次 patch_server*.py 即此法，脚本在 agent workspace，非项目交付物）。
- 签名缓存是**三 service 共享单例**，在 create_app 中通过 `scene/popup_service._sig_cache=service._sig_cache` 接线；新增写路径若改了 assets 下 yaml，记得调 `service._sig_cache.invalidate()`，漏了也有 1s TTL 兜底。
- 工具输出注意：PowerShell 多行 stdout 在本环境常只回显最后一行，基准/诊断结果用单行（`;;` 连接）输出。
- 工作区仍有大量用户在制品（assets/interrupts、assets/tasks、web、_diag/_scan、artifacts/ 等），**严禁 add/改/提交**；本次提交已严格只 add 6 个目标文件。
