from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Iterable, Any

from .account_state import AccountRunState


@dataclass(frozen=True)
class AccountTarget:
    id: str
    uuid: str
    plan_id: str
    fixed_rounds: int = 1
    server: str = ""

@dataclass
class PlanResult:
    ok: bool = True
    completion_done: bool = True
    tasks: list[dict] = field(default_factory=list)
    error: str = ""
    variables: list[dict] = field(default_factory=list)
    current_task: str | None = None


class AccountScheduler:
    """Serial outer coordinator; callbacks own device/vision/workflow details."""
    def __init__(self, accounts: Iterable[AccountTarget], *, inspect: Callable[[AccountTarget], str],
                 login: Callable[[AccountTarget], bool], identify: Callable[[AccountTarget], str],
                 run_plan: Callable[[AccountTarget, str, int], Any], logout: Callable[[AccountTarget], bool],
                 select_server: Callable[[AccountTarget], bool] | None = None,
                 bootstrap: Callable[[AccountTarget], bool] | None = None,
                 max_rounds: int = 100, account_failure_policy: str = "stop-all"):
        self.accounts = tuple(accounts); self.inspect, self.login, self.identify = inspect, login, identify
        self.run_plan, self.logout, self.select_server = run_plan, logout, select_server or login
        if max_rounds < 1 or max_rounds > 100:
            raise ValueError("max_rounds 必须在 1 到 100 之间")
        self.bootstrap, self.max_rounds = bootstrap or (lambda _a: True), max_rounds
        if account_failure_policy not in {"stop-all","continue-after-safe-exit"}:raise ValueError("account_failure_policy 无效")
        self.account_failure_policy=account_failure_policy;self.failed_accounts=set()
        self.index = 0; self.phase = "completion"; self.status = "stopped"; self.error = ""
        self.states = {item.id: AccountRunState(item.id, item.uuid, item.plan_id, "queued", 0, account_server=item.server) for item in self.accounts}
        self.completion_done = {item.id: False for item in self.accounts}

    def stop(self, message: str = ""):
        self.status, self.error = "stopped", message

    def step(self) -> bool:
        if self.status in {"stopped", "completed", "failed"}: return False
        while self.index<len(self.accounts) and self.accounts[self.index].id in self.failed_accounts:self.index+=1
        if self.index >= len(self.accounts):
            if self.phase == "completion": self.phase, self.index = "fixed", 0
            else: self.status = "completed_with_errors" if self.failed_accounts else "completed"; return False
            while self.index<len(self.accounts) and self.accounts[self.index].id in self.failed_accounts:self.index+=1
            if self.index>=len(self.accounts):self.status="completed_with_errors";return False
        target = self.accounts[self.index]; state = self.states[target.id]; state.phase = "bootstrap"; state.updated_at = datetime.now().astimezone()
        try:
            if not self.bootstrap(target): raise RuntimeError("弹窗清理工作流失败")
            scene = self.inspect(target)
            if scene == "home":
                state.phase = "identity"; actual = self.identify(target)
                if actual != target.uuid:
                    state.phase = "login"
                    if not self.logout(target) or not self.login(target): raise RuntimeError("当前账号与目标 UUID 不匹配，重新登录失败")
            elif scene == "login":
                state.phase = "login"
                if not self.login(target): raise RuntimeError("登录工作流失败")
            elif scene == "server":
                state.phase = "server"
                if not self.select_server(target): raise RuntimeError("区服选择工作流失败")
            else: raise RuntimeError("当前页面无法识别")
            state.phase = "identity"
            if self.identify(target) != target.uuid: raise RuntimeError("身份探测 UUID 不匹配")
            state.phase, state.round = "running", state.round + 1
            rounds = 1 if self.phase == "completion" else min(target.fixed_rounds, self.max_rounds)
            result = self.run_plan(target, self.phase, rounds)
            result = result if isinstance(result, PlanResult) else PlanResult(ok=bool(result), completion_done=bool(result))
            state.tasks,state.variables,state.current_task = result.tasks,result.variables,result.current_task
            if not result.ok:
                if self.account_failure_policy!="continue-after-safe-exit":raise RuntimeError(result.error or "账号方案执行失败")
                state.phase="logout"
                if not self.logout(target):raise RuntimeError("退出登录失败，已停止账号切换")
                if self.inspect(target) not in {"login","server"}:raise RuntimeError("退出后未进入安全登录状态，已停止账号切换")
                state.phase="failed";state.error=result.error or "账号方案执行失败";self.failed_accounts.add(target.id);self.index+=1
                if self.phase=="completion" and self.index>=len(self.accounts) and not all(done or account_id in self.failed_accounts for account_id,done in self.completion_done.items()):self.index=0
                return True
            if self.phase == "completion":
                self.completion_done[target.id] = result.completion_done
                if not result.completion_done:
                    # Keep this account active until all configured business
                    # completion conditions converge; only then switch account.
                    state.phase = "running"
                    return True
            state.phase = "logout"
            if not self.logout(target): raise RuntimeError("退出登录失败，已停止账号切换")
            if self.inspect(target) not in {"login", "server"}: raise RuntimeError("退出后未进入安全登录状态，已停止账号切换")
            state.phase = "completed"; self.index += 1
            if self.phase == "completion" and self.index >= len(self.accounts) and not all(done or account_id in self.failed_accounts for account_id,done in self.completion_done.items()): self.index = 0
            return True
        except Exception as exc:
            state.phase, state.error = "failed", str(exc); self.status, self.error = "failed", str(exc); return False

    def start(self): self.status = "running"; return True

    def snapshot(self):
        return {"status": self.status, "phase": self.phase, "current_account": self.accounts[self.index].id if self.index < len(self.accounts) else None,
                "accounts": [state.public() for state in self.states.values()]}

class GraphAccountScheduler:
    """Serial account-cycle scheduler for lifecycle v2 graphs."""
    def __init__(self, accounts:Iterable[AccountTarget], run_account:Callable[[AccountTarget,str,int,AccountRunState],PlanResult], account_failure_policy="stop-all"):
        if account_failure_policy not in {"stop-all","continue-after-safe-exit"}:raise ValueError("account_failure_policy 无效")
        self.accounts=tuple(accounts);self.run_account=run_account;self.index=0;self.phase="completion";self.status="stopped";self.error=""
        self.account_failure_policy=account_failure_policy;self.failed_accounts=set()
        self.states={a.id:AccountRunState(a.id,"",a.plan_id,"queued",0) for a in self.accounts};self.completion_done={a.id:False for a in self.accounts}
    def start(self):self.status="running";return True
    def stop(self,message=""):self.status="stopped";self.error=message
    def step(self):
        if self.status!="running":return False
        while self.index<len(self.accounts) and self.accounts[self.index].id in self.failed_accounts:self.index+=1
        if self.index>=len(self.accounts):
            if self.phase=="completion":self.phase="fixed";self.index=0
            else:self.status="completed_with_errors" if self.failed_accounts else "completed";return False
            while self.index<len(self.accounts) and self.accounts[self.index].id in self.failed_accounts:self.index+=1
            if self.index>=len(self.accounts):self.status="completed_with_errors";return False
        target=self.accounts[self.index];state=self.states[target.id];state.round+=1;state.phase="lifecycle";state.updated_at=datetime.now().astimezone()
        try:
            rounds=1 if self.phase=="completion" else target.fixed_rounds
            result=self.run_account(target,self.phase,rounds,state)
            state.tasks,state.variables,state.current_task=result.tasks,result.variables,result.current_task
            if not result.ok:
                if self.account_failure_policy!="continue-after-safe-exit":raise RuntimeError(result.error or "账号方案执行失败")
                state.phase="failed";state.error=result.error or "账号方案执行失败";self.failed_accounts.add(target.id);self.index+=1
                if self.phase=="completion" and self.index>=len(self.accounts) and not all(done or account_id in self.failed_accounts for account_id,done in self.completion_done.items()):self.index=0
                return True
            if self.phase=="completion":
                self.completion_done[target.id]=result.completion_done
                if not result.completion_done:
                    state.phase="running"
                    return True
            state.phase="completed";self.index+=1
            if self.phase=="completion" and self.index>=len(self.accounts) and not all(done or account_id in self.failed_accounts for account_id,done in self.completion_done.items()):self.index=0
            return True
        except Exception as exc:
            state.phase="failed";state.error=str(exc);self.status="failed";self.error=str(exc);return False
    def snapshot(self):
        return {"status":self.status,"phase":self.phase,"current_account":self.accounts[self.index].id if self.index<len(self.accounts) else None,"accounts":[s.public() for s in self.states.values()]}
