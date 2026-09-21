# Research Decisions

## 凭据保护

- **Decision**: Windows 首选 DPAPI；解密失败直接阻止运行。非 Windows 使用用户明确提供的本地密钥文件，禁止自动生成无法备份的隐式密钥。
- **Rationale**: 项目首个支持平台是 Windows；不新增依赖即可通过系统 API 保护本机密文，并避免把密钥写入仓库。
- **Alternatives**: 明文 YAML（违反宪章）；引入第三方 keyring（新增依赖和部署变量，暂不采用）。

## 方案继承

- **Decision**: 全局方案只在创建账号方案时复制快照。
- **Rationale**: 账号可独立调整，运行快照不受后续全局编辑影响。
- **Alternatives**: 实时继承需要冲突合并和版本树；账号直接绑定全局方案无法满足隔离管理。

## 生命周期工作流

- **Decision**: 复用现有 Task 命名 workflow、interface 和 React Flow/WorkflowExecutor；外层保存自由图节点、Task+Workflow 绑定、字段/字面量映射和路由。
- **Rationale**: 业务角色因游戏而异，平台只固定执行原语和安全路径，不需要第二套编辑器或硬编码 UUID。
- **Alternatives**: 将登录写死在调度器会失去跨游戏能力；允许手填 ID 会产生失效绑定。

## 运行状态

- **Decision**: 账号调度运行期间保留内存快照、当前节点和最近脱敏轨迹；停止后不自动恢复跨进程状态，旧 pause 入口明确不支持可恢复暂停。
- **Rationale**: 与现有 Daemon 生命周期一致，先避免凭据和静态变量的持久化泄露。
- **Alternatives**: 跨进程断点恢复留作后续规格，不能阻塞首版串行切换。

## 轮询阶段

- **Decision**: 外层维护 `completion` 与 `fixed_rounds` 两阶段；每账号默认固定轮数 1，可配置为正整数。
- **Rationale**: 内层 Scheduler 继续负责单账号任务语义，外层只决定何时切换账号和阶段。
- **Alternatives**: 改造现有 Scheduler 为多账号状态机会破坏单账号兼容。
