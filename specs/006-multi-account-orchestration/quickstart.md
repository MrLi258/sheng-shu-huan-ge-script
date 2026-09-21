# Quickstart Validation

## Prerequisites

```powershell
uv sync --extra dev --extra workbench
```

使用 FakeDevice 和合成 Scene/Task 文档，不连接真实游戏设备。

## Account CRUD

1. 启动工作台测试服务器。
2. 在账号字段模板创建登录账号、登录密码、角色 ID、区服等字段，再创建两个账号填写值；确认列表只显示敏感字段已设置状态。
3. 对标记 `unique` 的字段提交重复值，确认请求被拒绝。
4. 修改启用状态和顺序，确认返回顺序变化。

## Snapshot plan

1. 创建 global profile。
2. 为两个账号复制为 account plan。
3. 修改其中一个副本。
4. 重新读取 global profile 和另一个副本，确认均未改变。

## Serial run

1. 为 FakeDevice 准备页面识别、登录、选服、身份核验和退出 Workflow 及 v2 生命周期图。
2. 选择测试账号，先单节点 dry-run，再启动全链路 rehearsal；dry-run 不执行设备动作，rehearsal 仍提示可能真实登录/退出。
3. 断言两个账号按配置顺序执行，第二账号不会与第一账号并发。
4. 注入 identity-gate false、主页恢复失败和 safe-exit 失败，断言后续账号无设备动作。

## Round transition

1. 配置一个带 `complete_when` 的任务和一个无完成条件任务。
2. 运行首轮直到所有完成条件满足。
3. 断言进入 fixed-rounds，默认每账号只轮询一轮。
4. 将 fixed_rounds 改为 2，断言每账号完成两轮后再切换。

## Commands

```powershell
uv run pytest tests/test_account_*.py -q
pnpm --dir web test -- --run
pnpm --dir web build
```
