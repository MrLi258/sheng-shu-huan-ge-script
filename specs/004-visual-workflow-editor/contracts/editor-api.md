# 本地工作台 API 契约

- 所有 `/api/v1` 请求必须携带当前会话令牌。
- 修改请求必须通过本机 Origin 校验。
- 文件类参数必须解析并验证位于配置允许目录内。
- 任务保存采用 `validate → preview → commit`，commit 必须携带摘要和预览令牌。
- 运行、调试和 daemon 使用全局设备作业租约。
- WebSocket 事件包含递增序号，客户端可发现丢失并请求当前快照。

## 当前实现的端点

| 方法 | 路径（前缀 `/api/v1`） | 用途 |
|---|---|---|
| GET / POST | `/environment` / `/environment/check` | 配置摘要 / 实际 doctor 检查 |
| GET / POST | `/tasks` | 列出 / 创建任务 |
| GET / PUT | `/tasks/{id}` | 读取 / 确认保存 |
| POST | `/tasks/{id}/duplicate` | 复制任务 |
| GET | `/tasks/{id}/assets`、`/tasks/{id}/asset?file=...` | 素材目录及 PNG |
| POST | `/tasks/{id}/validate`、`/tasks/{id}/preview` | Loader 校验与文本差异 |
| GET | `/catalog/nodes`、`/catalog/scenes`、`/catalog/extensions` | 描述与引用目录 |
| POST | `/capture/screenshot` | ADB 或上传图片 |
| POST | `/capture/{mode}/preview` | 四种采集模式生成预览 |
| POST | `/capture/ocr-test` | OCR 与正则测试，不写文件 |
| POST | `/capture/commit` | 凭预览令牌提交；外部修改返回 409 |
| POST | `/recognize`、`/recognize/scenes` | 模板 / 场景识别 |
| POST | `/runs` | 开始运行 |
| GET | `/runs/{id}` | 运行结果 |
| POST | `/runs/{id}/{command}` | continue、step、confirm、stop |
| GET | `/daemon/state` | 状态与待确认操作 |
| POST | `/daemon/start`、`/daemon/pause`、`/daemon/stop`、`/daemon/confirm` | 调度控制 |
| GET | `/logs`、`/logs/{kind}/{name}` | 日志目录、文本与失败 PNG |
| WS | `/events` | 调试事件流；令牌和 Origin 同样校验 |

任务保存请求包含 `source_revision`、`yaml_text`、`layout`、`preview_token`、`confirmed: true`。必须使用 preview 返回的规范化 yaml_text，不能用预览之前的草稿替代。
采集提交请求包含 `preview_token`，不重新接受图片或 YAML，避免确认内容被替换。
任务预览令牌绑定任务 ID、源摘要、规范化 YAML 和布局，10 分钟有效、仅使用一次。预览返回文本 diff 和结构 changes。外部修改、替换内容、过期或重复提交均返回 409。

错误状态：401 会话失效；403 非工作台 Origin；409 冲突或设备忙；422 任务校验失败。
业务错误返回 code、message，Loader 错误另有 errors 列表（含节点 ID 和字段路径）；前端依照节点 ID 定位属性面板。认证中间件拒绝同样返回可读消息。

## 环境与运行补充

- `GET /environment/devices` 查询在线 serial；`POST /environment/preview` 接收 serial；`POST /environment/apply` 接收预览令牌。仅改变当前会话，运行中拒绝切换，不写本地配置。
- `POST /runs` 的 execute 还需 `execute_unlock` 等于 task，以及 `execute_serial` 等于当前设备。结束后授权失效。
- `/runs/{id}/breakpoints` 接收节点 ID 列表；GET 运行快照包含节点状态、调用栈、最新截图和 pending confirmation。
- 场景歧义确认使用 `choice`（前三名的零基索引）和 `accepted:true`，0 是有效选择，不代表取消。
- `recognize` 接受临时 overrides；只有后续任务预览/确认保存才持久化。
